# Assignment checklist

Use the [setup](../README.md), [walkthrough](../DEMO_GUIDE.md) and [engineering reference](ENGINEERING.md) together. Status distinguishes working local behavior from remaining submission steps.

| Requirement | Implementation | Demonstration | Evidence and status |
|---|---|---|---|
| Ten tomorrow visits, three technicians, four waiting | [Seed](../app/db/seed.py), [clock](../app/core/clock.py) | Operations Overview and scripts.demo inspect | [Seed tests](../tests/unit/test_demo.py) · Pass |
| Calling Agent and persisted responses | [Calling](../app/agents/calling.py) | Call Simulator, keys 1–3, M1 and M2 | [Persistence](../tests/integration/database/test_call_persistence.py) · Pass |
| Detail Agent, bilingual structured extraction and corrections | [Detail](../app/agents/detail.py), [schema](../app/schemas/detail.py) | V001 confirmation and M3–M4 | [Detail tests](../tests/unit/test_detail.py) · Pass |
| Decision Agent, reasons, urgent and unclear cases | [Decision](../app/agents/decision.py), [review](../app/services/review.py) | Human Review and M6 | [Decision tests](../tests/unit/test_decision.py) · Pass |
| Scheduling, protected reservations and backfill | [Scheduler](../app/services/scheduling.py), [batch](../app/services/batch.py) | Route A cancellation, reconcile and Route C | [Scheduling](../tests/integration/database/test_scheduling.py) and [race](../tests/integration/database/test_race.py) · Pass |
| Stateful LangGraph and resumable handoff | [Graph](../app/graph/workflow.py), [saver](../app/graph/checkpoint.py) | Resolve M1 and inspect history | [Graph tests](../tests/integration/database/test_graph.py) · Pass |
| LangChain prompts and model output | [Gemini provider](../app/services/extraction.py) | Optional live mode in README | [Detail persistence](../tests/integration/database/test_detail_persistence.py) · Earlier live verification, current demo uses fixtures |
| Multilingual FAQ, pricing and abstention | [Knowledge](../data/knowledge_base/demo.json), [answers](../app/rag/answer.py) | Knowledge Base, M7 | [Real CPU test](../tests/local/check_retrieval.py) · Pass |
| LangSmith success and technical failure | [Observer](../app/services/observability.py) | Execution Traces shows local history | [Observer tests](../tests/unit/test_observability.py) · Private verification complete, evaluator access pending |
| PostgreSQL schema, call history and schedule | [Tables](../app/db/models.py), [query](../scripts/tomorrow.sql) | scripts.demo inspect | [Schema and decisions](acceptance/schema.json) · Pass |
| MongoDB transcripts, extractions, decisions and handoffs | [Documents](../app/repositories/documents.py), [query](../scripts/handoffs.js) | Guide database section | [Mongo tests](../tests/integration/database/test_mongo.py) · Pass |
| Eight mandatory behaviors | [Runner](../scripts/acceptance.py) | python -m scripts.acceptance | [M1–M8 results](TEST_CASE_RESULTS.md) · 8/8 pass |
| Ten bilingual examples | [JSONL](../data/fine_tuning/repair_extraction.jsonl) | python -m scripts.validate_training_data | [Validation](FINE_TUNING_DATA.md) · Pass, no training |
| Working setup and database rationale | [README](../README.md), [launcher](../scripts/demo.py) | Quick start | [Setup tests](../tests/unit/test_setup.py) and clean-copy run · Pass |
| Flow diagram | [Source](../scripts/render_diagrams.py) | Compare with [edges](workflow.mmd) | [Flow PDF](diagrams/AGENT_FLOW.pdf) · Pass |
| One-page integration proposal | [Design](INTEGRATION_DESIGN.md) | Review API, events, tables and recovery | [Integration PDF](diagrams/INTEGRATION_DESIGN.pdf) · Pass, design only |
| Three-minute recording and explanation | [Suggested sequence](../DEMO_GUIDE.md) | Record a live walkthrough and rehearse the 20-minute review | Pending |

## Reproduction scope

On Windows x64 with Python 3.11.0, the isolated copy used a new virtual environment, cached pip wheels, separate Compose volumes and a new local model cache. Initial installation took about 9½ minutes on this computer. The virtual environment used about 1.70 GB before model files and database storage. The default suite passed 370 tests, including the seven setup and transfer cases. One separate multilingual CPU test passed. No tests failed or were skipped. The positive scenario moved V004, cancelled V003 and refilled both releases. Edge exercised all six pages. No live generation or hosted tracing ran during this verification.

## Evaluation rubric

| Area | Weight | Evidence and remaining risk |
|---|---:|---|
| Logic and test cases | 30 | Eight recorded outcomes, alternative consent and concurrent contention. Fixtures recognize a limited set of replies. |
| Working agent flow | 25 | Live local services, persistent interrupts and replay. Text simulates calls. |
| LangGraph, RAG and databases | 20 | Real stores, CPU retrieval, checkpoints and evidence checks. Retrieval covers a small catalog. Private trace access still needs arranging. |
| Integration design | 15 | Single-page contracts, ownership and recovery. Platform and phone adapters are proposals. |
| Code clarity and documentation | 10 | Pinned setup, source links, walkthrough and tests. Verification is limited to one Windows machine. |

Weights are the assignment criteria. No grade is estimated.
