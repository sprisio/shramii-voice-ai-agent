"""Offline HTTP acceptance against new UUID databases. Retain every cohort for review."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.core.config import Settings
from app.main import create_app
from app.services.fixture_extraction import AWAY, HI, VAGUE
from scripts.decision import CASES, MANDATORY, window

MENU = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
SQL = """SELECT t.id AS technician, t.name, s.label, v.id AS visit, v.customer_id,
v.appliance,v.status,a.source FROM assignments a
JOIN technicians t ON a.technician_id=t.id JOIN schedule_slots s ON a.slot_id=s.id
JOIN visits v ON a.visit_id=v.id
WHERE a.status='active' AND a.business_date=(now() AT TIME ZONE 'Asia/Kolkata')::date+1
ORDER BY t.id,s.id"""
CALLS = """SELECT id,workflow_run_id,visit_id,attempt_number,raw_key,response,outcome,created_at
FROM call_responses WHERE workflow_run_id=:run ORDER BY attempt_number"""
HANDOFF = {
    "_id": 1,
    "workflow_run_id": 1,
    "customer_id": 1,
    "visit_id": 1,
    "category": 1,
    "priority": 1,
    "resolution_status": 1,
    "created_at": 1,
}


def rows(s, sql, **args):
    return [dict(r) for r in s.execute(text(sql), args).mappings()]


class Check:
    def __init__(self, c, settings):
        self.c = c
        self.auth = {"Authorization": "Bearer " + settings.operator_token.get_secret_value()}
        ready = self.api("/ready")
        assert (
            ready["ready"] and ready["provider"] == "fixture" and not ready["tracing_enabled"]
        )
        self.w = c.app.state.get_runtime()
        assert self.w.generation is None and self.w.observer.client is None
        self.initial = self.api("/schedule")
        assert self.initial["metrics"]["occupied"] == 10
        assert len(self.api("/visits")) == 10 and len(self.api("/technicians")) == 3
        assert len(self.api("/waiting-list")) == 4
        self.report = dict(
            cohort=str(settings.api_cohort),
            ready=ready,
            initial=self.initial,
            index_size=self.w.search.index.ntotal,
            cases={},
        )

    def api(self, path, body=None, code=200):
        r = self.c.request(
            "GET" if body is None else "POST", path, json=body, headers=self.auth
        )
        assert r.status_code == code, (path, r.status_code, r.json().get("error"))
        return r.json()

    def start(self, visit, keys, replies):
        return self.api(
            "/workflows",
            dict(workflow_run_id=str(uuid4()), visit_id=visit, keys=keys, replies=replies),
        )

    def evidence(self, w):
        run = w["run"]
        with self.w.factory() as s:
            calls = rows(s, CALLS, run=run)
        visit = self.api("/visits/" + w["visit"])
        q = {"workflow_run_id": run}
        stored = {}
        for name, keys in {
            "call_transcripts": ["messages", "attempt_number"],
            "extracted_details": ["extracted"],
            "decision_logs": ["reason", "priority"],
            "handoff_events": ["category", "priority", "resolution_status"],
            "retrieval_events": ["result"],
        }.items():
            docs = list(
                self.w.db[name]
                .find(
                    q,
                    {
                        k: 1
                        for k in [
                            *keys,
                            "workflow_run_id",
                            "visit_id",
                            "customer_id",
                            "created_at",
                        ]
                    },
                )
                .sort("created_at", 1)
            )
            for row in docs:
                assert (
                    row["visit_id"] == w["visit"] and row["customer_id"] == visit["customer_id"]
                )
                if "result" in row:
                    result = row["result"]
                    row["result"] = {
                        k: result[k] for k in ("answer", "reason", "status", "provider")
                    }
                    row["hits"] = [
                        {"id": h["document"]["document_id"], "score": h["score"]}
                        for h in result["hits"]
                    ]
            stored[name] = docs
        assert all(
            x["visit_id"] == w["visit"] and str(x["workflow_run_id"]) == run for x in calls
        )
        assert {str(x["id"]) for x in calls} <= {x["_id"] for x in stored["call_transcripts"]}
        if w["decision"]:
            assert stored["decision_logs"] and len(w["decision"]["reason"].splitlines()) == 1
        pos = next(
            (r for r in self.api("/schedule")["positions"] if r["visit"] == w["visit"]), None
        )
        return dict(
            run=run,
            thread=w["thread"],
            checkpoint=w["checkpoint"],
            visit=visit,
            status=w["status"],
            path=w["history"],
            decision=w["decision"],
            answers=w["answers"],
            pending={k: v for k, v in (w["pending"] or {}).items() if k != "token"},
            sql=calls,
            mongo=stored,
            position=pos,
        )

    def case(self, i):
        visit, keys, replies = CASES[MANDATORY[i - 1]]
        first = None
        if i <= 4:
            w = self.start(visit, keys[:1], replies[:1])
            first = self.evidence(w)
            p = w["pending"]
            if i <= 2:
                assert p["kind"] == "ivr" and p["prompt"] == MENU and len(first["sql"]) == 1
                assert first["sql"][0]["outcome"] == "retry"
                reply = keys[1]
            else:
                assert p["kind"] == "customer" and p["prompt"]
                state = first["mongo"]["extracted_details"][0]["extracted"]
                assert state["requires_clarification"]
                if i == 3:
                    assert state["effective_intent"] == "unavailable"
                else:
                    assert state["collected"]["preferred_slot"] is None
                reply = replies[1]
            w = self.api(f"/workflows/{w['run']}/input", dict(token=p["token"], reply=reply))
        else:
            w = self.start(visit, keys, replies)
        a = self.evidence(w)
        self.report["cases"][f"M{i}"] = a
        a.update(first=first, inputs=dict(keys=keys, replies=replies))
        d = w["decision"]
        expected = [
            "invalid_exhausted",
            "no_answer_exhausted",
            "unavailable",
            "unclear",
            "full",
            "safety",
            "pricing",
            "no_contact",
        ]
        assert d["reason_code"] == expected[i - 1] and d["original"] == d["resulting"]
        original = next(x for x in self.initial["positions"] if x["visit"] == visit)
        assert all(
            a["position"][k] == original[k] for k in ("technician", "window", "customer")
        )
        assert [c["raw_key"] for c in a["sql"]] == keys
        m = a["mongo"]
        p = w["pending"]
        if i != 8:
            assert p["kind"] == ("approval" if i == 5 else "human")
            assert m["handoff_events"][0]["_id"] == p["case_id"]
            assert m["handoff_events"][0]["resolution_status"] == "pending"
        if i == 1:
            assert all("Invalid choice" in row["messages"][-1] for row in m["call_transcripts"])
            assert m["call_transcripts"][0]["messages"][0] == "Agent: " + MENU
        if i == 2:
            assert [r["messages"] for r in m["call_transcripts"]] == [["Event: No answer"]] * 2
        if i in (1, 2):
            assert d["follow_up"]
        if i == 3:
            assert a["sql"][0]["response"] == "confirm"
        if i == 4:
            assert all(
                x["extracted"]["collected"]["preferred_slot"] is None
                for x in m["extracted_details"]
            )
        if i == 5:
            full = [x for x in self.initial["positions"] if x["window"].startswith("09")]
            assert len(full) == 3 and all(x["visit"] for x in full) and p["options"] == [16]
            a["accepted"] = self.evidence(self.accept(w))
            assert a["accepted"]["position"]["window"] == "16:00-18:00"
        if i in (6, 7):
            body = dict(
                token=p["token"],
                case_id=p["case_id"],
                operator="tester",
                reason="Reviewed customer request",
            )
            path = f"/workflows/{w['run']}/resolve"
            if i == 6:
                assert m["handoff_events"][0]["priority"] == "urgent"
                assert a["position"]["urgent"] and not a["position"]["dispatch_ready"]
                a["blocked"] = self.api(path, body, 409)["error"]
                assert self.api("/workflows/" + w["run"]) == w
            else:
                assert m["retrieval_events"][0]["hits"] and "rag" in w["history"]
                ans = w["answers"][0]
                assert ans["reason"] == "unknown_repair" and not ans["sources"]
                assert not any(c.isdigit() for c in ans["answer"])
                a["resolved"] = self.evidence(self.api(path, body))
                assert a["resolved"]["status"] == "completed"
                assert (
                    a["resolved"]["mongo"]["handoff_events"][0]["resolution_status"]
                    == "resolved"
                )
                self.api(path, body, 409)
        if i == 8:
            again = self.evidence(self.start(visit, [], []))
            assert a["visit"]["suppressed"] and not again["sql"]
            for event in (a, again):
                assert (
                    not event["mongo"]["handoff_events"] and not event["decision"]["follow_up"]
                )
                assert event["status"] == "completed"
            assert not again["mongo"]["call_transcripts"]
            a["subsequent"] = again
        print("M", i, d["reason_code"], flush=True)

    def accept(self, w):
        p = w["pending"]
        return self.api(
            f"/workflows/{w['run']}/input",
            dict(
                token=p["token"],
                case_id=p["case_id"],
                action="accept",
                slot=16,
                reply="I accept 16:00-18:00",
            ),
        )

    def variants(self):
        def record(name, v, k, replies, code):
            a = self.evidence(self.start(v, k, replies))
            self.report["cases"][name] = a
            assert a["decision"]["reason_code"] == code

        record("valid_retry", "V001", ["7", "1"], [window(9)], "complete")
        record("clarified", "V004", ["1"], [VAGUE, window(11)], "complete")
        record(
            "revised",
            "V005",
            ["1"],
            [AWAY, "Actually cancel tomorrow's appointment."],
            "explicit_cancellation",
        )

    def stale(self):
        w = self.start(*CASES["D"])
        assert w["pending"]["options"] == [16]
        self.report["offer"] = self.evidence(w)
        for visit in ["V002", "V003"]:
            moved = self.start(visit, ["3"], [window(16)])
            assert moved["decision"]["decision_type"] == "move"
        a = self.evidence(self.accept(w))
        assert a["status"] == "pending" and a["position"]["window"] == "14:00-16:00"
        self.report["stale"] = a

    def business(self):
        question = "My AC is not cooling. How much does servicing cost?"
        jobs = [
            ("1", [window(9)]),
            ("1", [HI]),
            ("2", []),
            ("3", [window(16)]),
            ("1", [window(11)]),
            ("1", [VAGUE, VAGUE]),
            ("1", [window(14)]),
            ("1", [window(14)]),
            ("1", [question, "I live near SBI Bank.", "Come between 2 and 4 PM."]),
            ("1", [window(16)]),
        ]
        for n, (key, replies) in enumerate(jobs, 1):
            visit = f"V{n:03}"
            a = self.evidence(self.start(visit, [key], replies))
            self.report["cases"][visit] = a
            print(visit, a["decision"]["reason_code"], flush=True)
        cases = self.report["cases"]
        assert cases["V002"]["decision"]["decision_type"] == "confirm"
        assert cases["V009"]["answers"][0]["sources"] == ["ac"]
        assert cases["V004"]["decision"]["decision_type"] == "move"
        assert cases["V003"]["visit"]["status"] == "cancelled"
        assert cases["V006"]["pending"]["kind"] == "human"
        self.report["before_refill"] = self.api("/schedule")
        job = dict(operation_id=str(uuid4()))
        rec = self.api("/schedule/reconcile", job)
        assert rec["allocations"] and self.api("/schedule/reconcile", job)["replayed"]
        self.report["allocations"] = rec["allocations"]
        self.report["waiting"] = self.api("/waiting-list?include_allocated=true")

    def audit(self):
        self.report["final"] = self.api("/schedule")
        with self.w.factory() as s:
            schema = inspect(s.connection())
            tables = {
                name: [col["name"] for col in schema.get_columns(name)]
                for name in schema.get_table_names()
            }
            rev = s.scalar(text("select version_num from alembic_version"))
            assert rev == ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
            schedule = rows(s, SQL)
            assert len(schedule) == self.report["final"]["metrics"]["occupied"]
            for fields in [("technician", "label"), ("visit",)]:
                assert len({tuple(r[k] for k in fields) for r in schedule}) == len(schedule)
            assert not rows(
                s,
                """SELECT v.id FROM visits v LEFT JOIN customers c
              ON c.id=v.customer_id LEFT JOIN assignments a ON a.visit_id=v.id
              AND a.status='active' WHERE c.id IS NULL OR
              ((v.status='cancelled') <> (a.id IS NULL))""",
            )
            assert not rows(
                s,
                """SELECT w.customer_id FROM waiting_list w
               LEFT JOIN visits v ON v.id=w.allocated_visit
               LEFT JOIN assignments a ON a.visit_id=v.id AND a.status='active'
               LEFT JOIN waiting_windows x ON x.customer_id=w.customer_id
                 AND x.slot_id=a.slot_id
               WHERE w.status='allocated' AND (v.customer_id IS DISTINCT FROM w.customer_id
               OR x.slot_id IS NULL OR a.source!='waiting')""",
            )
            hist = rows(
                s,
                "SELECT visit_id,technician_id,slot_id,status FROM assignments "
                "WHERE status!='active' ORDER BY visit_id",
            )
            counts = rows(
                s,
                "SELECT count(*) customers, count(*) FILTER "
                "(WHERE contact LIKE 'mock:%') fictional FROM customers",
            )[0]
            assert counts["customers"] == counts["fictional"] == 14
        cases = list(self.w.db.handoff_events.find({}, HANDOFF).sort("created_at", 1))
        self.report.update(
            schema=tables,
            revision=rev,
            sql=SQL,
            schedule=schedule,
            history=hist,
            customers=counts,
            human_cases=cases,
        )
        return self.report


def run(mode):
    settings = Settings(
        api_cohort=uuid4(),
        api_provider="fixture",
        langsmith_tracing=False,
        operator_token=uuid4().hex,
    )
    with TestClient(create_app(settings)) as client:
        check = Check(client, settings)
        if mode == "mandatory":
            for i in range(1, 9):
                check.case(i)
        else:
            getattr(check, mode)()
        return check.audit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--business-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled")
    if args.output and args.output.exists():
        parser.error("Choose an unused evidence path")
    modes = (
        ["business"] if args.business_only else ["mandatory", "variants", "stale", "business"]
    )
    report = {mode: run(mode) for mode in modes}
    print(report["business"]["final"]["metrics"])
    if args.output:
        with args.output.open("x", encoding="utf8") as f:
            json.dump(report, f, default=str, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
