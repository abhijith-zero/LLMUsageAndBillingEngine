"""The boundary rule as pure functions."""
from datetime import UTC, datetime

import pytest

from app.errors import PaymentRequired, QuotaExceeded
from app.models import AI_TOKENS, API_CALL, Plan
from app.services.periods import current_period
from app.services.quota import assert_billable, check_quota

FREE = Plan(id="free", name="Free", api_call_limit=1_000, token_limit=100_000, monthly_fee_micros=0)
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def test_boundary_rule():
    assert check_quota(API_CALL, 999, 1, 1_000).allowed        # lands exactly on the limit
    assert not check_quota(API_CALL, 1_000, 1, 1_000).allowed  # one past it
    assert check_quota(API_CALL, 0, 1_000, 1_000).allowed
    assert not check_quota(API_CALL, 0, 1_001, 1_000).allowed


def test_429_with_reason_and_retry_after():
    with pytest.raises(QuotaExceeded) as exc:
        assert_billable("active", FREE, {API_CALL: 1_000, AI_TOKENS: 0}, {API_CALL: 1, AI_TOKENS: 10}, NOW)
    err = exc.value
    assert err.status == 429
    assert "1,000 used + 1 requested would exceed the limit of 1,000" in err.message
    assert err.details["resets_at"] == "2027-01-01T00:00:00+00:00"
    # 2026-12-10 12:00 UTC -> 2027-01-01 00:00 UTC = 21.5 days
    assert err.headers["Retry-After"] == str(int(21.5 * 86400))


def test_token_request_straddling_the_limit_is_rejected():
    with pytest.raises(QuotaExceeded) as exc:
        assert_billable("active", FREE, {API_CALL: 5, AI_TOKENS: 99_900}, {API_CALL: 1, AI_TOKENS: 101}, NOW)
    assert exc.value.details["usage_type"] == AI_TOKENS


def test_past_due_gets_402_even_with_quota_left():
    with pytest.raises(PaymentRequired) as exc:
        assert_billable("past_due", FREE, {API_CALL: 0, AI_TOKENS: 0}, {API_CALL: 1, AI_TOKENS: 1}, NOW)
    assert exc.value.status == 402


def test_period_is_calendar_month_utc():
    assert current_period(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == (
        datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
