from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.connections import sessions
from app.db.seed import seed
from app.repositories import relational as repo


def test_two_connections_one_position(engine, day):
    factory = sessions(engine)
    with factory.begin() as s:
        seed(s, day)
        for ref in ("V007", "V008"):
            repo.visit(s, ref).preferred_slot = 16
    gate = Barrier(2, timeout=8)

    def compete(ref):
        with factory() as s:
            try:
                with s.begin():
                    pid = s.scalar(text("select pg_backend_pid()"))
                    assert repo.available(s, day, "T002", 16)
                    gate.wait()
                    repo.reassign(s, ref, "T002", 16)
                return pid, "won", ref
            except IntegrityError as error:
                assert error.orig.diag.constraint_name == "uq_active_position"
                assert not s.in_transaction()
                assert s.scalar(text("select 1")) == 1
                return pid, "conflict", ref

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(compete, ref) for ref in ("V007", "V008")]
        results = [f.result(timeout=25) for f in futures]
    print("Independent backends", results)
    assert len({pid for pid, _, _ in results}) == 2
    assert sorted(status for _, status, _ in results) == ["conflict", "won"]
    loser = next(ref for _, status, ref in results if status == "conflict")
    with factory() as s:
        rows = repo.schedule(s, day)
        assert len(rows) == 10
        assert sum(a.technician_id == "T002" and a.slot_id == 16 for a in rows) == 1
        assert any(a.visit_id == loser and a.slot_id == 14 for a in rows)
