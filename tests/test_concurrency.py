"""Many requests at the same instant — the cases that break naive billing code.
These call the metering service directly from parallel threads, each with its
own database connection, so the row lock is genuinely exercised."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from app.db import SessionLocal
from app.errors import QuotaExceeded
from app.models import UsageEvent
from app.repositories import usage_events
from app.services import metering
from app.services.periods import current_period
from app.services.pricing import TokenUsage

TOKENS = TokenUsage(input_tokens=10, output_tokens=5)


def _record(tenant_id, key):
    with SessionLocal() as s:
        try:
            r = metering.record(s, tenant_id, key, f"fp-{key}", TOKENS, datetime.now(UTC))
            return ("ok", r.replayed)
        except QuotaExceeded:
            s.rollback()
            return ("429", None)


def test_20_parallel_retries_with_one_key_record_one_event(make_tenant):
    tid, _ = make_tenant()
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: _record(tid, "same-key"), range(20)))
    assert all(status == "ok" for status, _ in results)
    assert sum(1 for _, replayed in results if replayed is False) == 1   # exactly one original
    with SessionLocal() as s:
        assert usage_events.count_for_key(s, tid, "same-key") == 2       # api_call + ai_tokens


def test_parallel_requests_at_the_boundary_never_overshoot(make_tenant):
    tid, _ = make_tenant()
    with SessionLocal() as s:
        s.add(UsageEvent(tenant_id=tid, usage_type="api_call", quantity=990,
                         idempotency_key="preload", occurred_at=datetime.now(UTC)))
        s.commit()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda i: _record(tid, f"k-{i}"), range(30)))

    assert sum(1 for status, _ in results if status == "ok") == 10      # 990 + 10 = 1000
    assert sum(1 for status, _ in results if status == "429") == 20
    with SessionLocal() as s:
        start, end = current_period(datetime.now(UTC))
        assert usage_events.sum_for_period(s, tid, start, end)["api_call"] == 1_000
