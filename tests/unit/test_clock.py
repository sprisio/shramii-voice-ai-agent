from datetime import date, datetime, timedelta

import pytest

from app.core.clock import BusinessClock


@pytest.mark.parametrize(
    "instant,today,tomorrow",
    [
        ("2026-03-12T10:00:00Z", "2026-03-12", "2026-03-13"),
        ("2026-04-30T00:00:00Z", "2026-04-30", "2026-05-01"),
        ("2026-12-31T18:29:59Z", "2026-12-31", "2027-01-01"),
        ("2026-12-31T18:30:00Z", "2027-01-01", "2027-01-02"),
        ("2024-02-28T12:00:00Z", "2024-02-28", "2024-02-29"),
        ("2024-02-29T12:00:00Z", "2024-02-29", "2024-03-01"),
    ],
)
def test_calendar(instant, today, tomorrow):
    clock = BusinessClock(now=lambda: datetime.fromisoformat(instant))
    assert clock.today() == date.fromisoformat(today)
    assert clock.tomorrow() == date.fromisoformat(tomorrow)
    assert clock.now().utcoffset() == timedelta(hours=5, minutes=30)


def test_fixed_clock():
    fixed = datetime.fromisoformat("2026-08-01T18:30:00Z")
    clock = BusinessClock(now=lambda: fixed)
    assert clock.now().isoformat() == "2026-08-02T00:00:00+05:30"
    assert clock.now() == clock.now() == fixed
    assert BusinessClock("UTC", lambda: fixed).today() == fixed.date()


def test_naive_time_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        BusinessClock(now=lambda: datetime(2024, 1, 1)).now()
