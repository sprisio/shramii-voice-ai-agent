import json

import pytest

from scripts.validate_training_data import DATA, validate


def test_real_dataset():
    assert validate() == {"en": 5, "hi": 5}


@pytest.mark.parametrize(
    "bad",
    [
        "count",
        "blank",
        "malformed",
        "target",
        "role",
        "duplicate",
        "extra",
        "enum",
        "invented",
        "ambiguous",
        "urgency",
        "question",
        "history",
        "contact",
        "time",
        "missing",
        "encoding",
        "language",
    ],
)
def test_reject(tmp_path, bad):
    path = tmp_path / "invalid.jsonl"
    lines = DATA.read_text(encoding="utf8").splitlines()
    if bad == "count":
        lines.pop()
    elif bad == "blank":
        lines[4] = ""
    elif bad == "malformed":
        lines[0] = "{"
    elif bad == "duplicate":
        lines[2] = lines[0]
    else:
        idx = {"invented": 4, "ambiguous": 5, "urgency": 7, "question": 8, "history": 6}.get(
            bad, 0
        )
        row = json.loads(lines[idx])
        msgs = row["messages"]
        target = json.loads(msgs[-1]["content"])
        if bad == "role":
            msgs[0]["role"] = "assistant"
        if bad == "extra":
            target["assign"] = "T001"
        if bad == "enum":
            target["intent"] = "approve"
        if bad == "invented":
            target["landmark"] = "Oak Tower"
        if bad == "ambiguous":
            target["ambiguous"] = False
        if bad == "urgency":
            target["urgency"] = "normal"
        if bad == "question":
            target["customer_question"] = None
        if bad == "history":
            msgs[1]["content"] = msgs[1]["content"].splitlines()[-1]
        if bad == "contact":
            msgs[1]["content"] += " name@example.invalid"
        if bad == "time":
            target["preferred_time_text"] = "9"
        if bad == "missing":
            del target["requested_date"]
        if bad == "language":
            target["language"] = "hi"
        msgs[-1]["content"] = "{" if bad == "target" else json.dumps(target, ensure_ascii=False)
        lines[idx] = json.dumps(row, ensure_ascii=False)
    path.write_bytes(b"\xff" if bad == "encoding" else "\n".join(lines).encode())
    with pytest.raises(ValueError):
        validate(path)
