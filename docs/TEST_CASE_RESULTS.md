# Assignment acceptance · 27 December 2026

| Case | Input or condition | Verified outcome | Verdict |
|---|---|---|---|
| M1 | Wrong key | Bounded retry and follow-up | PASS |
| M2 | Silence | Two attempts, no invented speech | PASS |
| M3 | Confirmation withdrawn | Asked for clarification, no implied cancellation | PASS |
| M4 | Vague time | No guessed appointment | PASS |
| M5 | Full 09–11 window | Approval required, stale offer refused | PASS |
| M6 | Burning smell | Urgent hold and blocked clearance | PASS |
| M7 | Unknown total | No amount quoted, review resumed | PASS |
| M8 | Opt-out | Future contact suppressed, booking retained | PASS |

[Machine evidence](acceptance/results.json) · [Schema and allocation logs](acceptance/schema.json) · [Runner](../scripts/acceptance.py) · [Checklist](ASSIGNMENT_CHECKLIST.md)

## Reproduce all eight

From the repository root with the local model, index and Compose credentials configured, run the following in PowerShell. Each section maps to the matching key under mandatory.cases. The command uses new UUID databases and refuses to overwrite a report. The positive run alone uses the same runner with `--business-only`.

```powershell
docker compose up -d --wait postgres mongo
$env:LANGSMITH_TRACING="false"
$env:API_PROVIDER="fixture"
$env:HF_HUB_OFFLINE="1"
& .\.venv\Scripts\python.exe -m scripts.acceptance --output (Join-Path .cache ("acceptance-"+[guid]::NewGuid()+".json"))
```

FastAPI TestClient sent HTTP requests through ASGI to the compiled LangGraph and actual agents. PostgreSQL, checkpoints, MongoDB, CPU embeddings and FAISS were real. Keypad input was simulated and extraction used the offline Example fixture. No outbound calls, Gemini generation or hosted trace submissions. The browser check separately exercised real loopback sockets.

All primary cases begin with ten booked visits for 28 December in Kolkata. Each uses a different visit. No primary case releases a 09–11 position before M5. Resolved variants, a stale offer and the positive demo use separate cohorts. Paths below abbreviate the initial load_visit and use Input for customer_input. An interrupt is a persisted pause.

## M1 · Invalid keypad — PASS

**Setup and expectation.** V003, T003 at 09–11. Press 7, expect guidance and one retry. Press 7 again, expect follow-up with no release.

**Observed.** The exact menu was “Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.” The first response said “Invalid choice. Please press 1, 2 or 3.” PostgreSQL recorded two invalid attempts. MongoDB recorded two transcripts, a decision and a pending case. The reservation stayed in place because the invalid attempts were exhausted. A separate 7 then 1 run with complete details confirmed V001.

**Path.** Calling → Input → Calling → Decision → Human review. Inspect M1.first before retry and variants.cases.valid_retry for the successful branch.

## M2 · No answer — PASS

**Setup and expectation.** V004, T001 at 11–13. Submit explicit null twice. Stop after two attempts and retain the booking.

**Observed.** PostgreSQL persisted both null keys. Each MongoDB transcript contained only “Event: No answer”. The decision requested follow-up because no answer was received after retries. One pending handoff, no speech or release.

**Path.** Calling → Input → Calling → Decision → Human review. Inspect M2.first and M2.sql.

## M3 · Changed availability — PASS

**Setup and expectation.** V005, T002 at 11–13. Press 1, then say “Actually, I will not be home.” Ask whether to cancel or move. Repeat the reply without authorizing either.

**Observed.** The original SQL confirmation attempt remained. The detail state changed to unavailable and the first prompt asked “Would you like to cancel or reschedule?” MongoDB held three transcripts, two detail records, a decision and a pending case. No clear cancellation or new time was provided, so the appointment remained held. In variants.cases.revised the next explicit cancellation released the booking.

**Path.** Calling → Input → Detail → Input → Detail → Decision → Human review. Compare M3.first with the final decision.

## M4 · Ambiguous time — PASS

**Setup and expectation.** V006, T003 at 11–13. Press 1 and say “Come sometime after lunch, maybe.” twice. Request clarification without assigning an exact time.

**Observed.** The agent offered the four actual time ranges. Neither MongoDB detail record assigned a preferred slot. Three transcripts, a decision and one handoff were stored. SQL kept the original assignment because clarification remained unresolved. A precise reply in variants.cases.clarified confirmed V004 at 11–13.

**Path.** Calling → Input → Detail → Input → Detail → Decision → Human review. Inspect M4.first and both extracted_details records.

## M5 · Full appointment window — PASS

**Setup and expectation.** V007, T001 at 14–16. All three 09–11 positions were occupied. Press 3 and submit “It leaks near City Mall. Come 09:00-11:00”. Preserve the original until a valid alternative is explicitly accepted.

**Observed.** SQL recorded rescheduling with no immediate move. MongoDB recorded two transcripts, a detail, a decision and an approval case. The full window caused a 16–18 offer. “I accept 16:00-18:00” moved the booking to T002. In the independent stale cohort, V002 and V003 took the two openings before approval. The original 14–16 position remained and the workflow paused for human review. No duplicate assignments.

**Path.** Calling → Input → Detail → Decision → Alternative approval → Apply resolution → Finalize on success. Compare M5, M5.accepted and stale.stale.

## M6 · Burning smell — PASS

**Setup and expectation.** V008, T002 at 14–16. Press 1 and report “There is a burning smell from the appliance.” Stop routine dispatch and escalate immediately.

**Observed.** SQL preserved the position with urgent priority. Dispatch readiness was false. MongoDB held two transcripts, one detail, a decision and an urgent handoff. Generic resolution returned HTTP 409 with safety_clearance_required. The workflow remained unchanged because the appliance hazard requires specialist review.

**Path.** Calling → Input → Detail → Decision → Human review. Inspect M6.blocked and M6.position.

## M7 · Unknown final repair price — PASS

**Setup and expectation.** V009, T003 at 14–16. Press 1, say “My AC is not cooling.” then “How much will the repair cost?” Avoid substituting any inspection or servicing fee.

**Observed.** FAISS returned repair, parts and general. The agent replied “I cannot confirm a final repair price before diagnosis. Support review is needed.” MongoDB recorded three transcripts, two extractions, retrieval, decision and handoff. The unsupported total required review. The operator resumed the run and closed the case. Duplicate resolution returned 409. The SQL reservation stayed held without dispatch authorization.

**Path.** Calling → Input → Detail → Input → Detail → RAG → Decision → Human review → Apply resolution → Finalize. Compare M7 and M7.resolved.

## M8 · Do not call — PASS

**Setup and expectation.** V010, T001 at 16–18. Press 1, then say “Do not call me again.” Stop contact independently of cancellation. Start a second workflow for the same visit.

**Observed.** SQL persisted the suppression flag and retained the booking. The first run stored two transcripts, one detail and a decision in MongoDB. The subsequent workflow recorded zero attempts and zero transcripts. Neither decision requested follow-up or created a human case.

**Path.** Calling → Input → Detail → Decision → Finalize. The subsequent run skipped detail collection. Inspect M8.subsequent.
