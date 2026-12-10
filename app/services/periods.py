"""The billing period is the calendar month in UTC. One definition, used by
quota checks, the /usage rollup and the Retry-After header."""
import math
from datetime import UTC, datetime


def current_period(now: datetime) -> tuple[datetime, datetime]:
    """(first instant of this month, first instant of next month), both UTC. End is exclusive."""
    now = now.astimezone(UTC)
    start = datetime(now.year, now.month, 1, tzinfo=UTC)
    end = datetime(now.year + 1, 1, 1, tzinfo=UTC) if now.month == 12 else datetime(now.year, now.month + 1, 1, tzinfo=UTC)
    return start, end


def seconds_until_reset(now: datetime) -> int:
    _, end = current_period(now)
    return max(1, math.ceil((end - now.astimezone(UTC)).total_seconds()))
