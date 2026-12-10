import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AI_TOKENS, API_CALL, UsageEvent
from app.services.pricing import TokenUsage


def sum_for_period(session: Session, tenant_id: uuid.UUID, start: datetime, end: datetime) -> dict[str, int]:
    """Total quantity per usage type in [start, end). Uses ix_usage_events_tenant_type_time."""
    rows = session.execute(
        select(UsageEvent.usage_type, func.coalesce(func.sum(UsageEvent.quantity), 0))
        .where(UsageEvent.tenant_id == tenant_id,
               UsageEvent.occurred_at >= start,
               UsageEvent.occurred_at < end)
        .group_by(UsageEvent.usage_type)
    ).all()
    totals = {API_CALL: 0, AI_TOKENS: 0}
    for usage_type, total in rows:
        totals[usage_type] = int(total)
    return totals


def token_breakdown(session: Session, tenant_id: uuid.UUID, start: datetime, end: datetime) -> TokenUsage:
    """Per-category token totals for the period — the input to the monthly cost."""
    row = session.execute(
        select(func.coalesce(func.sum(UsageEvent.input_tokens), 0),
               func.coalesce(func.sum(UsageEvent.cached_input_tokens), 0),
               func.coalesce(func.sum(UsageEvent.output_tokens), 0),
               func.coalesce(func.sum(UsageEvent.reasoning_tokens), 0))
        .where(UsageEvent.tenant_id == tenant_id,
               UsageEvent.usage_type == AI_TOKENS,
               UsageEvent.occurred_at >= start,
               UsageEvent.occurred_at < end)
    ).one()
    return TokenUsage(*(int(v) for v in row))


def insert_request_events(session: Session, tenant_id: uuid.UUID, idempotency_key: str,
                          tokens: TokenUsage, occurred_at: datetime, api_calls: int = 1) -> tuple[int, int]:
    """Insert the two events one billable request produces (api_call + ai_tokens).
    Returns (api_call_event_id, ai_tokens_event_id)."""
    api_event = UsageEvent(tenant_id=tenant_id, usage_type=API_CALL, quantity=api_calls,
                           idempotency_key=idempotency_key, occurred_at=occurred_at)
    token_event = UsageEvent(tenant_id=tenant_id, usage_type=AI_TOKENS, quantity=tokens.quota_tokens,
                             input_tokens=tokens.input_tokens,
                             cached_input_tokens=tokens.cached_input_tokens,
                             output_tokens=tokens.output_tokens,
                             reasoning_tokens=tokens.reasoning_tokens,
                             idempotency_key=idempotency_key, occurred_at=occurred_at)
    session.add_all([api_event, token_event])
    session.flush()  # unique constraint is checked here
    return api_event.id, token_event.id


def count_for_key(session: Session, tenant_id: uuid.UUID, idempotency_key: str) -> int:
    return session.execute(
        select(func.count()).select_from(UsageEvent)
        .where(UsageEvent.tenant_id == tenant_id, UsageEvent.idempotency_key == idempotency_key)
    ).scalar_one()
