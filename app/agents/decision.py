"""Terminal decisions and separately authorized operator continuations."""

import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import Receipt
from app.rag.evidence import appliances
from app.repositories import relational as repo
from app.schemas.decision import Outcome, Request, Resolution
from app.services.decision_rules import approved, policy
from app.services.review import case, publish
from app.services.scheduling import BookingConflict, lock_day, locked, move, outcome, position


def _evidence(s, request: Request):
    c = request.call
    run = c.workflow_run_id
    n = c.attempts_used + int(c.call_status == "suppressed")
    ivr = repo.receipt(s, f"ivr:{run}:{n}")
    if not ivr or ivr.result["result"] != c.model_dump(mode="json"):
        raise ValueError("Unverified IVR result")
    d = request.detail
    turn = d.turn if d else 0
    if repo.receipt(s, f"detail:{run}:{turn + 1}"):
        raise ValueError("Missing newer detail turn")
    if d:
        row = repo.receipt(s, f"detail:{run}:{turn}")
        if not row or row.result["state"] != d.model_dump(mode="json"):
            raise ValueError("Unverified detail result")
    rag = repo.receipt(s, f"rag:{run}:{turn}")
    if (rag.result if rag else None) != (
        request.rag.model_dump(mode="json") if request.rag else None
    ):
        raise ValueError("Unverified retrieval result")
    return ivr.result, row.result["reply"] if d else None


def _apply(s, clock, day, active, request: Request):
    c = request.call
    d = request.rag.state if request.rag else request.detail
    ivr, reply = _evidence(s, request)
    v, customer, a = locked(s, c.visit_id, day, c.customer_id)
    action, code = policy(request, day, a.slot_id if a else -1, customer.do_not_call)
    if code != "safety" and (
        v.version != ivr.get("version")
        or v.status != "booked"
        or not a
        or str(a.id) != ivr.get("assignment")
    ):
        raise ValueError("Stale or ineligible reservation")
    before = position(a) if a else None
    facts = d.collected if d else None
    context = dict(
        intent=d.effective_intent if d else c.normalized_intent,
        details=facts.model_dump() if facts else None,
        question=d.customer_question if d else None,
        retrieval_reason=request.rag.result.reason if request.rag else None,
        report=reply if code == "safety" else None,
    )
    options = []
    # A model intent alone is never cancellation authority.
    if (
        action == "cancel"
        and d
        and not re.fullmatch(
            r"(?:actually[ ,]+)?(?:please )?cancel (?:my |the |tomorrow's )?"
            r"(?:appointment|visit)"
            r"(?: tomorrow)?[.!]?|मेरी अपॉइंटमेंट रद्द करें।?",
            reply.strip(),
            re.I,
        )
    ):
        action, code = "review", "unclear"
    if action in {"move", "confirm"} and not _selected(s, c, d, action):
        action, code = "review", "approval"
    if action in {"move", "confirm"}:
        if facts.appliance and not (appliances(facts.appliance) & appliances(v.appliance)):
            action, code = "review", "mismatch"
        elif action == "move":
            a, options = move(s, v, a, facts.preferred_slot)
            if a.id == before.assignment_id:
                action, code = "alternatives", "full"
        elif a.technician_id not in active:
            action, code = "review", "inactive"
    if action == "cancel":
        repo.release(s, v.id)
        v.status = "cancelled"
        a = None
    elif action in {"move", "confirm"}:
        v.problem, v.landmark, v.preferred_slot = (
            facts.problem,
            facts.landmark,
            facts.preferred_slot,
        )
        v.status = "confirmed"
    elif action in {"review", "alternatives", "follow_up"}:
        if v.status not in {"cancelled", "completed"}:
            v.status = "review"
        if code == "safety":
            v.priority = "urgent"
    return outcome(
        s,
        clock,
        c.workflow_run_id,
        v,
        action,
        code,
        before,
        a,
        review=action in {"review", "alternatives", "follow_up"},
        suppressed=customer.do_not_call,
        options=options,
        context=context,
    )


def _selected(s, c, d, action):
    """Check the source utterance, since an extractor could omit a negation."""
    for n in range(d.turn, 0, -1):
        row = repo.receipt(s, f"detail:{c.workflow_run_id}:{n}")
        observed = row.result["state"].get("observed") or {}
        if observed.get("preferred_time_text"):
            reply = row.result["reply"]
            if (
                action == "move"
                and c.normalized_intent != "reschedule"
                and not re.search(
                    r"\breschedule\b|\bmove my (visit|appointment)\b", reply, re.I
                )
            ):
                return False
            # A fault such as "not cooling" in a different sentence does not negate
            # the time selection. Keep negations in the actual selection clause.
            raw = observed["preferred_time_text"].casefold()
            clauses = [part for part in re.split(r"[।.!]", reply) if raw in part.casefold()]
            return approved(
                clauses[0] if len(clauses) == 1 else reply, d.collected.preferred_slot
            )
    return False


def _commit(factory, db, clock, run, ref, payload, apply):
    key = f"decision:{run}"
    day = clock.tomorrow()
    with factory.begin() as s:
        active = lock_day(s, day)
        replayed = bool(repo.receipt(s, key))
        try:
            record = repo.once(s, key, "decision", payload, lambda: apply(s, day, active), ref)
        except IntegrityError as exc:
            raise BookingConflict(
                "Assignment conflict, transaction rolled back. Retry."
            ) from exc
    return publish(db, Outcome.model_validate(record).model_copy(update={"replayed": replayed}))


def decide(request: Request, *, factory, db, clock) -> Outcome:
    return _commit(
        factory,
        db,
        clock,
        request.call.workflow_run_id,
        request.call.visit_id,
        request.model_dump(mode="json"),
        lambda s, day, active: _apply(s, clock, day, active, request),
    )


def recover(run: UUID, *, factory, db) -> Outcome:
    with factory() as s:
        record = s.get_one(Receipt, f"decision:{run}")
        result = Outcome.model_validate(record.result)
    return publish(db, result.model_copy(update={"replayed": True}))


def resolve_case(command: Resolution, *, factory, db, clock) -> Outcome:
    stored = case(db, command.case_id)
    if not stored:
        raise ValueError("Missing case")
    original = Outcome.model_validate(stored["context"])
    payload = command.model_dump(mode="json")

    def apply(s, day, active):
        prior = repo.receipt(s, f"decision:{original.workflow_run_id}")
        if (
            not prior
            or prior.result != stored["context"]
            or original.case_id != command.case_id
            or stored["resolution_status"] != "pending"
        ):
            raise ValueError("Invalid or closed case")
        closed = s.scalar(
            select(Receipt.id).where(
                Receipt.category == "decision",
                Receipt.visit_id == original.visit_id,
                Receipt.payload["case_id"].astext == str(command.case_id),
                Receipt.result["review_required"].as_boolean().is_(False),
            )
        )
        if closed:
            raise ValueError("Case already resolved")
        v, c, a = locked(s, original.visit_id, day, original.customer_id)
        if v.version != original.version or not a or position(a) != original.original:
            raise ValueError("Stale review")
        action, code = "resolve", command.action
        options = []
        if code != "reviewed" and original.reason_code != "full":
            raise ValueError("Expected an alternative offer")
        if code == "accept":
            target = command.approved_slot
            reply = command.customer_reply
            if (
                target not in original.alternatives
                or c.do_not_call
                or v.priority == "urgent"
                or not approved(reply, target)
                or not re.fullmatch(r"I accept [0-9:]+-[0-9:]+", reply, re.I)
            ):
                raise ValueError("Explicit approval of offered time required")
            a, options = move(s, v, a, target)
            if a.id == original.original.assignment_id:
                action, code = "hold", "stale_offer"
            else:
                action, code = "move", "approved_move"
                facts = original.context["details"]
                v.problem, v.landmark = facts["problem"], facts["landmark"]
                v.preferred_slot, v.status = target, "confirmed"
        elif code == "decline":
            v.status = "booked"
        elif code == "no_response":
            action = "hold"
        return outcome(
            s,
            clock,
            command.operation_id,
            v,
            action,
            code,
            original.original,
            a,
            options=options,
            review=action == "hold",
            new_case=False,
            suppressed=c.do_not_call,
            context={"resolution": payload, "parent_run": str(original.workflow_run_id)},
        )

    return _commit(factory, db, clock, command.operation_id, original.visit_id, payload, apply)
