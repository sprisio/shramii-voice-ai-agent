"""Calendar dates in the service's business timezone."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo


def utc_now() -> datetime:
    return datetime.now(UTC)


class BusinessClock:
    def __init__(self, timezone: str = "Asia/Kolkata", now: Callable[[], datetime] = utc_now):
        self.zone = ZoneInfo(timezone)
        self._now = now

    def now(self) -> datetime:
        instant = self._now()
        if instant.utcoffset() is None:
            raise ValueError("The clock requires a timezone-aware datetime")
        return instant.astimezone(self.zone)

    def today(self) -> date:
        return self.now().date()

    def tomorrow(self) -> date:
        return self.today() + timedelta(days=1)
