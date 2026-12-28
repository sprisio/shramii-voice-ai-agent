import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.db.seed import BOOKINGS, QUEUE, SLOTS
from app.repositories.documents import Handoff

DATA = Path(__file__).resolve().parents[2] / "data"


def test_scenarios():
    cases = json.loads((DATA / "mock/scenarios.json").read_text(encoding="utf8"))
    assert list(cases) == [f"C{i:03}" for i in range(1, 11)]
    assert [row[1] for row in BOOKINGS] == [
        "AC",
        "Refrigerator",
        "Washing machine",
        "Microwave",
        "Refrigerator",
        "AC",
        "Washing machine",
        "Refrigerator",
        "AC",
        "Microwave",
    ]
    assert cases["C003"] == ["7"] and cases["C004"] == [None]
    for n, phrase in enumerate(
        [
            "not be home",
            "after lunch",
            "09:00-11:00",
            "burning smell",
            "repair cost",
            "Do not call",
        ],
        5,
    ):
        assert phrase in cases[f"C{n:03}"][-1]
    assert all(hours and set(hours) <= set(SLOTS) for *_, hours in QUEUE)
    extra = json.loads((DATA / "samples/independent.json").read_text(encoding="utf8"))
    assert set(extra) == {
        "cancellation",
        "rescheduling",
        "waiting_allocation",
        "retry",
        "hindi",
        "hinglish",
        "known_faq",
        "unknown_faq",
    }


def test_example_requires_valid_document():
    doc = json.loads((DATA / "samples/synthetic_handoff.json").read_text())
    assert Handoff(**doc).category == "synthetic_demo"
    with pytest.raises(ValidationError):
        Handoff(**doc, unknown="unexpected")
