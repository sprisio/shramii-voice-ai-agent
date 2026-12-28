"""Read-only audit of the ten ordered assignment examples."""

import json
import re
from collections import Counter
from pathlib import Path
from unicodedata import normalize

from app.schemas.detail import Extraction
from app.services.detail_rules import hazard, slot_for

DATA = Path(__file__).resolve().parents[1] / "data/fine_tuning/repair_extraction.jsonl"
PRIVATE = re.compile(
    r"@|https?://|(?:\d[\s().+-]*){7}|AIza|lsv2_|sk-|bearer\s|"
    r"api[_ -]?key|password|secret|token\s*[:=]|-----BEGIN",
    re.I,
)
QUOTE = (
    "appliance",
    "problem",
    "landmark",
    "preferred_time_text",
    "requested_date",
    "customer_question",
    "evidence",
)
WINDOWS = {1: 9, 2: 9, 3: 14, 4: 16, 5: 11, 10: 14}
APPLIANCES = {
    1: "AC",
    2: "फ्रिज",
    3: "washing machine",
    5: "microwave",
    8: "वॉशिंग मशीन",
    9: "refrigerator",
    10: "माइक्रोवेव",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def parse(line):
    obj = json.loads(line, object_pairs_hook=unique)
    require(isinstance(obj, dict) and set(obj) == {"messages"}, "bad record")
    msgs = obj["messages"]
    require(isinstance(msgs, list) and len(msgs) == 3, "expected three messages")
    for msg, role in zip(msgs, ["system", "user", "assistant"], strict=True):
        require(
            isinstance(msg, dict)
            and set(msg) == {"role", "content"}
            and msg["role"] == role
            and isinstance(msg["content"], str)
            and msg["content"].strip(),
            "message format",
        )
        require(not PRIVATE.search(msg["content"]), "possible private data")
    target = json.loads(msgs[-1]["content"], object_pairs_hook=unique)
    require(
        isinstance(target, dict) and set(target) == set(Extraction.model_fields),
        "include every Extraction key exactly once",
    )
    return msgs[1]["content"], Extraction.model_validate(target, strict=True)


def meaning(i, context, reply, x):
    lang = "hi" if i % 2 == 0 else "en"
    script = r"[\u0900-\u097f]" if lang == "hi" else "[A-Za-z]"
    other = r"[A-Za-z]" if lang == "hi" else r"[\u0900-\u097f]"
    require(
        x.language == lang and re.search(script, reply) and not re.search(other, reply),
        "language mismatch",
    )
    for key in QUOTE:
        value = getattr(x, key)
        require(value is None or value in reply, "ungrounded fact")
    intent = {4: "reschedule", 7: "unavailable", 9: "question"}.get(i, "provide_details")
    require(x.intent == intent and x.correction == (i == 7), "intent or correction")
    require(
        x.appliance == APPLIANCES.get(i) and bool(x.problem) == (i in APPLIANCES),
        "appliance or problem",
    )
    require(bool(x.landmark) == (i in {1, 2, 3, 10}), "landmark mismatch")
    require(x.requested_date == {4: "कल", 7: "tomorrow"}.get(i), "incorrect date")
    time = x.preferred_time_text
    require(
        bool(time) == (i in WINDOWS or i == 6) and x.ambiguous == (i == 6), "time or ambiguity"
    )
    if time:
        require(slot_for(time) == WINDOWS.get(i), "unsupported or invented window")
    if i == 6:
        require("शायद" in time and slot_for(reply) is None, "ambiguous time")
    require(
        x.urgency == (hazard(reply) or "normal") and (x.urgency == "urgent") == (i == 8),
        "hazard mismatch",
    )
    if i == 8:
        require(x.evidence == "जलने की गंध", "missing hazard evidence")
    question = "How much will the repair cost?" if i == 9 else None
    require(x.customer_question == question, "question mismatch")
    if i == 7:
        require(
            "I confirm tomorrow's visit." in context and "won't be home" in reply,
            "missing change context",
        )
    else:
        require(not context, "unexpected history")


def validate(path: Path = DATA):
    lines = path.read_text(encoding="utf8").splitlines()
    require(len(lines) == 10 and all(s.strip() for s in lines), "expected ten nonempty lines")
    seen = set()
    counts = Counter()
    for i, line in enumerate(lines, 1):
        try:
            user, x = parse(line)
            context, _, reply = user.rpartition("\nLatest reply: ")
            key = " ".join(normalize("NFKC", reply).casefold().split())
            require(key and key not in seen, "duplicate or empty reply")
            seen.add(key)
            meaning(i, context, reply, x)
            counts[x.language] += 1
        except (ValueError, TypeError) as exc:
            # No raw input or validation payload in error reports.
            reason = str(exc) if type(exc) is ValueError else "invalid JSON or schema"
            raise ValueError(f"Line {i}: {reason}") from None
    require(counts == {"hi": 5, "en": 5}, "language balance")
    return dict(counts)


if __name__ == "__main__":
    try:
        print("Validated Extraction targets", validate())
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
