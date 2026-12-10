"""Demo data. Safe to run again: it RESETS the three demo tenants to a known state.

    docker compose exec api python -m scripts.seed

  acme     Free, no usage
  globex   Free, no usage
  initech  Free, pre-loaded to 999 / 1,000 API calls and 99,000 / 100,000 tokens
           (ready for the quota-boundary probe)

The demo API keys are fixed and printed below. They are demo credentials for a
local database, not secrets.
"""
from datetime import UTC, datetime

from sqlalchemy import delete

from app.db import SessionLocal
from app.models import IdempotencyRecord, Subscription, UsageEvent
from app.repositories import tenants
from app.repositories.plans import ensure_plans
from app.services.pricing import TokenUsage

DEMO_TENANTS = {
    "acme": "mk_demo_acme",
    "globex": "mk_demo_globex",
    "initech": "mk_demo_initech",
}
BACKFILL_KEY = "seed-backfill"


def seed() -> None:
    now = datetime.now(UTC)
    with SessionLocal() as session:
        ensure_plans(session)
        for name, api_key in DEMO_TENANTS.items():
            tenant = tenants.get_by_name(session, name)
            if tenant is None:
                tenant = tenants.create(session, name, api_key)
            else:
                tenant.api_key_hash = tenants.hash_api_key(api_key)
                tenant.plan_id, tenant.status, tenant.stripe_customer_id = "free", "active", None
                for model in (UsageEvent, IdempotencyRecord, Subscription):
                    session.execute(delete(model).where(model.tenant_id == tenant.id))
            session.flush()

            if name == "initech":
                # 999 API calls + 99,000 tokens already used this month
                session.add(UsageEvent(tenant_id=tenant.id, usage_type="api_call", quantity=999,
                                       idempotency_key=BACKFILL_KEY, occurred_at=now))
                backfill = TokenUsage(input_tokens=80_000, cached_input_tokens=20_000,
                                      output_tokens=15_000, reasoning_tokens=4_000)
                session.add(UsageEvent(tenant_id=tenant.id, usage_type="ai_tokens", quantity=backfill.quota_tokens,
                                       input_tokens=backfill.input_tokens,
                                       cached_input_tokens=backfill.cached_input_tokens,
                                       output_tokens=backfill.output_tokens,
                                       reasoning_tokens=backfill.reasoning_tokens,
                                       idempotency_key=BACKFILL_KEY, occurred_at=now))
        session.commit()

    print("Seeded demo tenants (X-API-Key header):")
    for name, api_key in DEMO_TENANTS.items():
        note = "  <- 999/1000 API calls, 99,000/100,000 tokens" if name == "initech" else ""
        print(f"  {name:<8} {api_key}{note}")


if __name__ == "__main__":
    seed()
