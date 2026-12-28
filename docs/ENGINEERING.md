# Engineering reference

[Workflow PDF](diagrams/AGENT_FLOW.pdf) · [Compiled edges](workflow.mmd) · [Integration proposal](INTEGRATION_DESIGN.md)

## Execution and recovery

The [runtime](../app/api/runtime.py) opens one isolated PostgreSQL and MongoDB pair per cohort. Each workflow has its own UUID. The [graph](../app/graph/workflow.py) has 11 registered nodes plus START and END. The [service](../app/graph/service.py) serializes the thread with an advisory lock and matches the start fingerprint on replay. A PostgreSQL saver in the workflow_checkpoints schema stores state across interrupts. The resume token belongs to the pending step. A stale submission gets HTTP 409.

The [Calling Agent](../app/agents/calling.py) checks suppression and records even wrong keys and silence. Cancellation bypasses detail collection. The [Detail Agent](../app/agents/detail.py) validates extraction, retains revisions and clarifies ambiguity within a bounded loop. Questions can return to the same run. Safety and opt-out take precedence.

The [Decision Agent](../app/agents/decision.py) records a reason and delegates writes to [scheduling](../app/services/scheduling.py). A full window requires explicit consent to an offered alternative and a fresh capacity check. Human resolution resumes the thread. A resolved case can still protect the assignment from dispatch. The [batch](../app/graph/batch.py) reconciles after all ten original visits. Only still-empty releases can go to eligible waiting customers in queue order within approved windows.

See [models](../app/db/models.py), [initial migration](../migrations/versions/0001_initial.py) and [slot labels](../migrations/versions/0002_slot_label.py). SQL locks and partial unique indexes prevent conflicting active assignments. The [race test](../tests/integration/database/test_race.py) exercises contention. SQL receipts let replay complete pending MongoDB publication using stable identifiers. There is no distributed transaction. Inspect [document projections](../app/repositories/documents.py) and [schema evidence](acceptance/schema.json).

## Retrieval and observability

The [index](../app/rag/index.py) checks the corpus digest, encoder revision, unit lengths and vector checksum. CPU FAISS uses 384-dimensional vectors. In calibration, positives started at 0.4256 and unsupported queries reached 0.6848. The 0.40 threshold admits candidates. [Evidence checks](../app/rag/evidence.py) require matching appliance, topic and fee scope. Ask one question at a time. Unknown totals require review even if a nearby inspection fee is retrieved.

The [observer](../app/services/observability.py) records local history separately from sanitized LangSmith export. Pending review is a business outcome. A technical failure has an error category. Hosted success and controlled failure were verified privately in earlier runs.

## REST inventory

See [handlers](../app/api/routes.py) and [contracts](../app/api/contracts.py). Operator routes require the server-side bearer token. Keep the entire service on loopback.

| Method and path | Purpose | Operator |
|---|---|---|
| GET /health | Process liveness without database or model I/O | No |
| GET /ready | SQL, MongoDB, checkpoint and index checks, configuration flags | No |
| GET /visits | Tomorrow's visits without contact details | No |
| GET /visits/{visit_id} | One visit | No |
| GET /technicians | Active technician roster | No |
| GET /waiting-list | Ordered pending queue | No |
| POST /workflows | Start or replay a scripted or interactive run | No |
| GET /workflows/{run_id} | Current safe summary and pending token | No |
| GET /workflows/{run_id}/conversation | Recorded dialogue and selected fields | Yes |
| GET /workflows/{run_id}/result | Terminal result, 409 while unfinished | No |
| POST /workflows/{run_id}/input | Resume IVR, detail input or alternative approval | No |
| POST /workflows/{run_id}/resolve | Record linked human disposition | Yes |
| POST /workflows/{run_id}/retry | Recover a failed checkpoint step | Yes |
| POST /batches | Run the ten approved scripts and reconcile | Yes |
| GET /batches/{batch_id} | Reload per-visit IDs, counts and schedule metrics | Yes |
| GET /schedule | Active technician grid, holds, vacancies and utilization | No |
| POST /schedule/reconcile | Apply eligible FIFO to remaining releases | Yes |
| GET /reviews | Up to 100 cases filtered by status, priority, category or visit | Yes |
| GET /reviews/{case_id} | Case summary | Yes |
| POST /knowledge/ask | Evidence-checked answer with document IDs and scores | No |
| GET /trace/{run_id} | Local stage, usage, error and submission metadata | Yes |

## Manual startup fallback

After installing dependencies, generate local settings once. Inspection uses the same initializer as the API. It creates the cohort databases, runs Alembic to head, seeds once, initializes document collections and executes the schedule and human-case queries.

```powershell
$p = ".\.venv\Scripts\python.exe"
& $p scripts/credentials.py
docker compose up -d --wait postgres mongo
& $p -m scripts.database check
& $p -m scripts.demo inspect
& $p -m scripts.rag download
& $p -m scripts.rag build
$env:API_PROVIDER="fixture"
$env:LANGSMITH_TRACING="false"
& $p -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In another terminal run `& .\.venv\Scripts\python.exe -m streamlit run frontend/app.py --server.address 127.0.0.1 --server.port 8501`. Match any custom API port in DASHBOARD_API_URL. For the **separate** base shramii database only, run `& $p -m alembic upgrade head`, then `& $p -m scripts.database init-mongo`, `& $p -m scripts.database seed` and `& $p -m scripts.database counts`. Use the cohort commands for UI demonstrations.
