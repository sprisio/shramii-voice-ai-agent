# Evaluator walkthrough

The dispatcher starts with ten booked visits and four waiting customers. A protected appointment occupies capacity even when it is unsafe to dispatch. Watch both counts as you work.

## Open the console

Use Windows x64, Python 3.11, Git and Docker Desktop. Follow the [first installation](README.md#quick-start) once. From the root in PowerShell run

```powershell
$p = ".\.venv\Scripts\python.exe"
& $p -m scripts.demo setup
& $p -m scripts.demo api
```

In another terminal run `& .\.venv\Scripts\python.exe -m scripts.demo ui`. Open [Operations Overview](http://127.0.0.1:8501) and [Swagger](http://127.0.0.1:8000/docs). Check **Offline fixture**, tomorrow’s date and 10/12 occupied. All inputs are fictional. Use the provided replies because fixture extraction recognizes specific wording.

**Start each route with untouched bookings.** Between routes stop both servers with Ctrl+C. Run `& .\.venv\Scripts\python.exe -m scripts.demo fresh`, repeat the startup commands above and reload the browser. Old databases remain available. New simulation changes the workflow only.

## Route A · Follow a reservation

1. In **Call Simulator** leave Simulation on Interactive call. Select V001 in Customer visit. Click **Start simulated call**, **1 · Confirm**, then **Send reply** with the default leak, City Mall and 09–11 example. The assignment is preserved. Inspect the execution path and reason.
2. Choose **New simulation**, select **M1 · Invalid keypad** and start. V003 exhausts its attempts. In **Human Review** open the V003 case, enter a resolution note such as “Reviewed invalid input” and click **Record review**. Under **Technician Schedule** look for [Review hold](docs/acceptance/schedule.png). Resolving the case does not make it dispatch ready.
3. In **Execution Traces** click **Use last workflow**, then **Inspect execution**. Check the pause, operator action and final status. This is the local record. In **Knowledge Base** click **Find answer** for the default servicing question and inspect the cited document.
4. Return to Call Simulator. Choose **New simulation**, Interactive call and V002. Start and press **2 · Cancel**. Under Technician Schedule find the release and click **Reconcile released positions**. W001 can accept that window. Check the updated queue and calendar.

## Route B · Mandatory cases

Use a fresh cohort. In Call Simulator select the corresponding M1–M8 simulation and start each in order. Use New simulation between cases. Leave the M5 alternative pending while inspecting the other cases.

| Example | What to inspect |
|---|---|
| M1 / V003 and M2 / V004 | Two wrong keys or two unanswered attempts. The booking remains protected. |
| M3 / V005 and M4 / V006 | A withdrawn confirmation and unclear time both require clarification. |
| M5 / V007 | 09–11 is full. An alternative requires explicit approval. The original assignment stays in place. |
| M6 / V008 | Burning smell creates urgent review and blocks routine clearance. |
| M7 / V009 | Unknown total repair price produces no invented quote. Inspect the handoff and evidence. |
| M8 / V010 | Opt-out suppresses future calls and preserves the reservation. |

Use the automated runner below to exercise approval, stale competition, suppression replay and alternate resolutions independently of the browser.

## Route C · Batch and rescheduling

In a fresh cohort select **Run Confirmation Batch** in Operations Overview, then **Run 10 simulated calls**. Compare the schedule and waiting list after reconciliation. The separate positive demonstration below shows V003 cancelling, V004 moving to 16–18 and two eligible customers taking the released positions.

## Evidence and database queries

Use a third PowerShell terminal at the root. The first command displays the current dashboard cohort, schema revision, counts, [SQL schedule](scripts/tomorrow.sql) and MongoDB human cases. Compare the date and visit IDs to the UI. Inspect the [table schema](docs/acceptance/schema.json) and [saved records](docs/acceptance/results.json).

```powershell
$p = ".\.venv\Scripts\python.exe"
& $p -m scripts.demo inspect
$db = & $p -c "from app.core.config import Settings; print('shramii_decision_'+Settings().api_cohort.hex)"
if ($db -notmatch '^shramii_decision_[0-9a-f]{32}$') { throw 'Check cohort' }
$query = Get-Content -Raw scripts/handoffs.js
docker compose exec -T mongo mongosh --quiet --eval "db.getSiblingDB('admin').auth('coordinator',process.env.MONGO_INITDB_ROOT_PASSWORD); db=db.getSiblingDB('$db'); $query"
```

The [MongoDB query](scripts/handoffs.js) lists pending and resolved cases. To show one saved transcript after Route A, reuse the validated database name in the same terminal.

```powershell
docker compose exec -T mongo mongosh --quiet --eval "db.getSiblingDB('admin').auth('coordinator',process.env.MONGO_INITDB_ROOT_PASSWORD); printjson(db.getSiblingDB('$db').call_transcripts.findOne({visit_id:'V001'}))"
```

Run the [eight cases](docs/TEST_CASE_RESULTS.md) plus the positive demonstration in independent databases. The output file must be new. For only the positive demo use `& $p -m scripts.acceptance --business-only`.

```powershell
& $p -m scripts.acceptance --output (Join-Path .cache ("acceptance-"+[guid]::NewGuid()+".json"))
& $p -m scripts.validate_training_data
Get-Content -Encoding UTF8 data/fine_tuning/repair_extraction.jsonl
```

The [ten examples](data/fine_tuning/repair_extraction.jsonl) are training samples only.

## Suggested three-minute route

| Time | Show |
|---|---|
| 0–25 s | Date, capacity, text simulation and graph |
| 25–65 s | V001 confirmation and validated details |
| 65–105 s | Review, trace and protected appointment |
| 105–135 s | V002 cancellation and W001 allocation |
| 135–165 s | Schema, SQL schedule, saved transcript and handoff query |
| 165–180 s | Eight-case report, dataset and integration page |

## Safe shutdown

Press Ctrl+C in the dashboard and API terminals. From this project root run `docker compose stop postgres mongo`. Keep .env private and retain both volumes.
