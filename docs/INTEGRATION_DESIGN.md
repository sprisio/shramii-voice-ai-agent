# Connecting Shramii to a booking platform

[One-page submission](diagrams/INTEGRATION_DESIGN.pdf) · [SVG](diagrams/INTEGRATION_DESIGN.svg) · [PNG](diagrams/INTEGRATION_DESIGN.png) · [Implemented flow](ENGINEERING.md)

![Proposed integration, contracts, data ownership and recovery](diagrams/INTEGRATION_DESIGN.png)

The goal is to let a customer change tomorrow’s appointment through Shramii while another channel, such as a dispatcher’s console, may also edit it. **Only the booking platform can confirm the integrated result.** All external contracts, adapter tables, workers and phone connections below are proposals.

## Implemented standalone system

Streamlit calls FastAPI over loopback. LangGraph coordinates the Calling, Detail and Decision Agents. Text simulates an interactive voice response (IVR) keypad. LangChain and Gemini or offline fixtures extract structured replies. Pydantic validates them. Retrieval-augmented generation (RAG) grounds answers in a local FAISS index. Application rules enforce consent and occupancy. A human can resume a saved review. Closing a case alone grants no dispatch clearance. LangSmith can receive private, sanitized diagnostics.

| Client → FastAPI today | Responsibility |
|---|---|
| `POST /workflows` | Start a visit or replay the same run with matching inputs |
| `GET /workflows/{run_id}` | Inspect progress and the pending input token |
| `POST /workflows/{run_id}/input` | Supply the expected keypad response, detail reply or alternative approval with the current token |
| `POST /workflows/{run_id}/resolve` | Authenticated operator submits a linked disposition |
| `POST /batches` | Authenticated operator runs ten scripts and then reconciles releases |
| `GET /schedule` | Inspect assignments, holds and vacancies |

The [route inventory](ENGINEERING.md) covers 21 method/path pairs. The server holds the operator bearer token. Local simulation routes include unauthenticated access. Keep these private. The proposed boundary would require HTTPS, scoped service credentials, tenant isolation and separate operator authorization. Never forward operator credentials to a phone provider.

### Current data ownership

| Store | Records and purpose |
|---|---|
| PostgreSQL | `customers`, `technicians`, `visits`, `schedule_slots` and `assignments` hold operational facts. Locks and unique active assignment indexes protect scarce capacity. |
| PostgreSQL | `waiting_list` and `waiting_windows` retain queue order and approved windows. `call_responses` records keypad outcomes. `operation_receipts` supports replay and pending document recovery. |
| PostgreSQL saver | LangGraph stores resumable state under the separate `workflow_checkpoints` schema. A thread lock serializes execution for a run. |
| MongoDB | `call_transcripts`, `extracted_details`, `retrieval_events`, `decision_logs` and `handoff_events` retain variable-length evidence and review history. `workflow_traces` records local diagnostics. |

See [database](../app/db/models.py), [scheduling](../app/services/scheduling.py) and [workflow](../app/graph/workflow.py). SQL, document writes and external delivery have separate commit boundaries.

## Proposed authority and change protocol

The platform owns customer records, contact preferences, technicians, bookings and availability. Shramii owns conversations, workflow progress, review evidence and delivery state. Local booking rows become read models of accepted versions. Integration requires changing the standalone commit boundary for every booking writer, including operator decisions and waiting-list allocation. Simply forwarding completed local writes would allow conflicting promises.

1. Map a tenant and external booking ID to a local visit in proposed `booking_map`. Associate each workflow run with that mapping. Carry the run ID for correlation. Give each distinct authorized change its own operation ID.
2. The adapter calls `GET /bookings/{id}` to import the current booking, preferences and version. Check suppression before contact. Query `GET /availability` before offering a time and again before submission. Preserve the original while waiting for explicit approval.
3. Save the validated intent in proposed `pending_operations` with expected version, approved slot, operation ID and request fingerprint. Commit an outbound work item in `event_outbox` in the same local transaction. A worker sends `POST /changes` with the operation ID as `Idempotency-Key` and booking version as `If-Match`. Reject key reuse with different content.
4. The platform must check version and capacity atomically with the change. For example, if version 8 replaced version 7 while the customer answered, a 409 or 412 leaves the current platform state intact. Refresh both reads, withdraw stale offers and obtain new consent for a different time.
5. On timeout or pending acceptance, query `GET /operations/{id}` by operation ID before retrying. Only an authoritative success lets Shramii update the mirror, store the accepted version and enqueue a confirmation together. Reconcile missing local results by polling pending operations and comparing versions. Escalate ambiguous discrepancies to an operator.

## Proposed signed webhooks

| Direction | Example events |
|---|---|
| Platform → adapter | `booking.created`, `booking.updated`, `booking.cancelled`, `availability.changed` |
| Adapter → platform | `visit.confirmed`, `visit.cancelled`, `visit.rescheduled`, `review.created`, `waiting_list.allocated`, `contact.opted_out` |

Illustrative outbound body with fictional identifiers

```json
{
  "event_id": "evt-42", "type": "visit.confirmed", "schema_version": 1,
  "booking_id": "B-17", "booking_version": 8, "operation_id": "op-5",
  "workflow_run_id": "2a892bf4-244a-4ad5-933d-d8471faabd1d",
  "occurred_at": "2026-12-27T08:00:00Z"
}
```

- Verify the sender’s signature over the delivery timestamp and raw body on HTTPS. Use a managed signing key per sender, reject expired timestamps and unexpected tenants or schemas. A fresh delivery signature covers each retry of the same event ID. Omit contact details and transcripts.
- Commit a unique sender, tenant and event ID in proposed `event_inbox` before returning 2xx. Acknowledge identical duplicates without repeating work. Flag changed bodies under the same ID. A receipt means delivery only. A new booking may initially lack a run or operation ID. Availability events can identify a resource window instead of a booking.
- Process asynchronously. Ignore superseded versions, refresh gaps from the platform and match echoes to originating operations. Stop local contact immediately on opt-out, even during sync delays. Cancellation is independent.
- Retry network errors, 429 and temporary server errors with exponential backoff and jitter, honoring Retry-After. For example, cap delivery at five attempts. Quarantine invalid payloads and permanent failures. Move exhausted events to a dead-letter queue, alert an operator and replay with the same identifiers after reconciliation.

## Recovery boundaries

| Failure | Response |
|---|---|
| Local duplicate run or stale reply | Match the run fingerprint and receipts. Reject conflicting input or an expired resume token. |
| Local wrong key or silence | Allow at most one retry, then preserve the reservation for follow-up. |
| Local model failure | Bound transient retries and route unresolved extraction to review. Never infer consent from a failed response. |
| Local unsupported price | Abstain, retain retrieval evidence and request human review. |
| Local urgent hazard | Prioritize the case and protect dispatch. Ordinary operator resolution cannot clear a safety hazard. |
| Local SQL failure | Roll back an uncommitted transaction. Check the receipt on replay. |
| Local MongoDB publication failure | Repair pending documents from the committed receipt using stable IDs. Avoid repeating the booking mutation. |
| Local restart | Reopen the checkpoint on the same run. Resume with valid input or retry a recoverable failed step through the protected route. |
| Proposed duplicate delivery | Deduplicate events in the inbox and reuse results for identical operation keys. |
| Proposed platform timeout | Keep the operation pending. Check status and bound retries. Withhold confirmation. |
| Proposed stale slot | Refresh authoritative state and request approval for alternatives. |
| Proposed persistent callback failure | Dead-letter and reconcile against platform state before redelivery. |

## Limits and next production decisions

There is no external synchronization, public webhook receiver, durable delivery worker or real dialer today. A future telephony adapter could translate authenticated provider events to keypad and reply inputs, link call IDs to runs, recheck consent before every attempt and suppress late callbacks. Before launch, agree on provider retention, access controls, version semantics, retry limits and escalation ownership. Test simultaneous edits, lost acknowledgements and outages against a platform sandbox.
