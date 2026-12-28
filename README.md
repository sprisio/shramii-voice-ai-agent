# Shramii AI — Repair Visit Coordinator

A repair dispatcher has ten visits tomorrow, three technicians and four customers waiting. Shramii simulates the confirmation calls, collects the fault, a nearby landmark and a preferred time, then builds a technician schedule. Every decision includes a reason. An unconfirmed reservation can stay protected without telling a technician to travel.

[Quick start](#quick-start) · [Demo guide](DEMO_GUIDE.md) · [Eight case results](docs/TEST_CASE_RESULTS.md) · [Assignment checklist](docs/ASSIGNMENT_CHECKLIST.md) · [Agent flow](docs/diagrams/AGENT_FLOW.pdf) · [Integration page](docs/diagrams/INTEGRATION_DESIGN.pdf)

## Quick start

Use a clean copy in a short writable path on **Windows x64**, PowerShell, Python **3.11.0** on PATH, Git for the test suite and Docker Desktop running Linux containers with Compose. Check `python --version`. Allow several GB of disk space. Initial setup needs internet for PyPI wheels, Docker images and the pinned Hugging Face multilingual MiniLM model (471 MB of weights). CPU inference works without CUDA.

Run from the extracted root in a fresh PowerShell window. Stop on any command error. No activation, execution policy change or provider key is needed.

```powershell
python -m venv .venv
$p = ".\.venv\Scripts\python.exe"
& $p -m pip install --upgrade pip==26.3.1
& $p -m pip install --only-binary=:all: -r requirements.txt
& $p -m pip check
& $p -m scripts.demo setup
& $p -m scripts.demo api
```

Keep the API running. In a second PowerShell window at the same root run

```powershell
& .\.venv\Scripts\python.exe -m scripts.demo ui
```

Open the [dashboard](http://127.0.0.1:8501), [readiness check](http://127.0.0.1:8000/ready) or [Swagger](http://127.0.0.1:8000/docs). The first knowledge query may take longer while the CPU model loads. Check for **Offline fixture** and 10 occupied positions out of 12.

**Try a confirmation.** In Call Simulator select V001, start the simulated call, press 1 and send the preselected reply. Inspect the reason and open Technician Schedule. Use the [walkthrough](DEMO_GUIDE.md) for cancellation, waiting-list allocation, review and a separate batch run.

![Operations dashboard with fictional visits](docs/acceptance/overview.png)

### Returning and stopping

Repeat `& .\.venv\Scripts\python.exe -m scripts.demo setup` to start the same databases and verify local assets. Repeat the two server commands. Stop each terminal with Ctrl+C, then run `docker compose stop postgres mongo` from this copy. This retains both volumes.

Each cohort covers tomorrow in Asia/Kolkata. Refreshing the browser keeps that cohort. For another date or an untouched demo, stop both servers, run `& .\.venv\Scripts\python.exe -m scripts.demo fresh`, repeat setup and start both servers. Reload the page. Only the cohort UUID changes. Keep the previous UUID privately if you plan to inspect historical databases. [Manual fallback and API inventory](docs/ENGINEERING.md).

## Configuration and provider modes

[.env.example](.env.example) documents the settings. Setup creates a private .env with independent database passwords, operator token, cohort and Compose project name. Keep it with the local volumes. Never share it. Shell variables can override dotenv values. Start without inherited project settings.

| Settings | Purpose |
|---|---|
| APP_NAME, APP_ENV, DEBUG, LOG_LEVEL | Local runtime and diagnostics |
| BUSINESS_TIMEZONE, CALL_MAX_RETRIES | Asia/Kolkata and one additional keypad attempt by default |
| COMPOSE_PROJECT_NAME, COORD_PG_PORT, COORD_MONGO_PORT | Separate project and free loopback ports selected from 35432 and 37019 upward |
| COORD_PG_PASSWORD, COORD_MONGO_PASSWORD, MONGODB_DATABASE | Generated credentials, base database shramii. Leave POSTGRES_URL and MONGODB_URL blank. |
| API_COHORT, OPERATOR_TOKEN, DASHBOARD_API_URL | Stable dataset UUID, server-side operator access and loopback API URL |
| API_PROVIDER, GEMINI_MODEL, GEMINI_API_KEY | Fixture by default. Optional Gemini model ID and key for live extraction |
| LANGSMITH_TRACING, LANGSMITH_ENDPOINT, LANGSMITH_PROJECT, LANGSMITH_API_KEY | Off by default. Use the endpoint for the account region and a private project if deliberately enabled. |
| EMBEDDING_MODEL, RETRIEVAL_TOP_K | Keep the supplied pinned model and top three. The API uses fixed search defaults. Local weights live under .cache/minilm and the generated index is indexes/minilm.json. |

**Offline demonstration.** The launcher forces fixture mode and disables hosted tracing. Scripted English and Hindi inputs use fixed extraction examples. The graph, database transactions, multilingual embeddings and FAISS search are real. No outbound phone calls occur. Only use fictional data.

**Optional live Gemini.** Earlier runs verified LangChain with Gemini. Arbitrary language input requires a supported model and a private key. After setup, set GEMINI_MODEL and GEMINI_API_KEY locally. In a separate terminal in place of the fixture API run the commands below. Provider requests may incur cost. Keep tracing off unless explicitly testing it.

```powershell
$env:API_PROVIDER="gemini"
$env:LANGSMITH_TRACING="false"
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Restart the dashboard and check its provider indicator. For a private LangSmith session configure the endpoint, project and key, then explicitly enable tracing on the manual backend. Execution Traces reads local history. Earlier hosted success and controlled failure were verified privately. Evaluator access remains pending.

## Architecture and decisions

[Workflow diagram](docs/diagrams/AGENT_FLOW.pdf) · [Engineering notes](docs/ENGINEERING.md) · [Proposed booking integration](docs/INTEGRATION_DESIGN.md) · [All diagram formats](docs/diagrams/README.md)

Streamlit calls 21 FastAPI operations through HTTP. LangGraph routes each visit and resumes interrupted workflows from PostgreSQL checkpoints.

| Agent | Responsibility |
|---|---|
| Calling | Check contact preferences, simulate keypad responses, record every attempt and limit retries |
| Detail | Extract structured fields through LangChain and Pydantic or a fixture, clarify ambiguity and handle revised intent |
| Decision | Apply deterministic policy, preserve consent and route safety concerns to a person |

Retrieval-augmented generation uses [18 bilingual FAQ and price entries](data/knowledge_base/demo.json). Evidence checks distinguish a known servicing fee from an unknown total repair price. Unsupported questions trigger review. Rebuild after catalog changes with `& .\.venv\Scripts\python.exe -m scripts.rag build` and restart the API.

**PostgreSQL** owns structured customer, technician, visit, response, assignment and waiting-list records. Transactions, locks and unique active indexes protect each technician/date/window and each visit against duplicate bookings. Reconciliation fills actual releases in eligible queue order. [Tomorrow’s SQL query](scripts/tomorrow.sql).

**MongoDB** stores variable-length transcripts, extracted JSON, decisions, retrieval evidence, local traces and review records. Run and visit IDs connect these documents to SQL. A replay receipt enables repair after partial publication. [Human-handoff query](scripts/handoffs.js).

## Verification and evidence

Run after setup with both databases healthy. The default suite includes real database integration, graph, API and dashboard tests. The second command explicitly exercises local CPU retrieval. Acceptance uses isolated databases with fixture extraction.

```powershell
$p = ".\.venv\Scripts\python.exe"
& $p -m pytest -q
& $p -m pytest -q tests/local/check_retrieval.py
& $p -m scripts.acceptance
& $p -m scripts.validate_training_data
& $p -m ruff check
& $p -m ruff format --check
& $p -m pip check
```

[Eight observed outcomes](docs/TEST_CASE_RESULTS.md) · [Recorded evidence](docs/acceptance/results.json) · [Ten English and Hindi JSONL examples](data/fine_tuning/repair_extraction.jsonl) · [Dataset format](docs/FINE_TUNING_DATA.md). No model training was performed.

## Troubleshooting and limits

- **Docker unavailable or ports reserved** — Start Docker Desktop. If necessary change the two COORD ports in .env to unused ports and repeat setup. Keep the original passwords.
- **API or UI port busy** — Set DASHBOARD_API_URL to an unused loopback address such as http://127.0.0.1:8002 and restart both processes. Use `scripts.demo ui --ui-port 8502` with the project interpreter for a different dashboard port.
- **Interrupted download** — Repeat setup. Completed files are reused and partial model weights can resume. The final digest must match. Initial setup cannot run entirely offline without the artifacts.
- **Old visit date or used batch** — Select a fresh cohort as described above. A batch requires ten untouched appointments. The separate base database CLI does not display dashboard records.
- **Protected operations unavailable** — Verify both processes use the same root and .env. Keep the token server-side. Do not paste expanded Compose configuration into logs.

This is a loopback demonstration with fictional data, administrative local database accounts and no retention job. Real telephony and external booking synchronization are proposed extensions. AI coding assistance was used for implementation, tests and documentation.

## Repository map

| Location | Contents |
|---|---|
| [app](app) | Agents, graph, API, policies, retrieval, storage and traces |
| [frontend](frontend) | Six Streamlit views and HTTP client |
| [migrations](migrations) and [Compose](compose.yaml) | Alembic schema and local services |
| [data](data) | Mock cases, catalog, evaluation samples and JSONL |
| [scripts](scripts) and [tests](tests) | Setup, walkthrough tools, queries and regression checks |
| [docs](docs) | Design, evidence and diagrams |
| [requirements.in](requirements.in) and [requirements.txt](requirements.txt) | Direct dependencies and tested Windows pins. Optional diagram tooling is separate. |
