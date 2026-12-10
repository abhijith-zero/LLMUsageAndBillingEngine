"""The heart of the engine: record one billable request exactly once.

Three layers make double-counting impossible:
  1. a row lock on the tenant  -> requests for one tenant run one at a time
  2. an idempotency record     -> a retry gets the ORIGINAL response back, no new event
  3. a unique DB constraint     -> even buggy code cannot insert a 2nd event for the same key
"""
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import IdempotencyConflict
from app.models import AI_TOKENS, API_CALL
from app.repositories import idempotency, plans, tenants, usage_events
from app.services import quota
from app.services.periods import current_period
from app.services.pricing import TokenUsage, api_call_cost_micros, format_usd, token_cost_micros


@dataclass(frozen=True)
class MeterResult:
    status_code: int
    body: dict
    replayed: bool


def request_fingerprint(method: str, path: str, payload: dict) -> str:
    """SHA-256 of the request in canonical form (sorted keys, no spaces), so
    the same key reused with a DIFFERENT body can be detected."""
    canonical = json.dumps({"method": method, "path": path, "body": payload},
                           sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _replay_or_conflict(record, fingerprint: str) -> MeterResult:
    if record.request_hash != fingerprint:
        raise IdempotencyConflict(
            "This Idempotency-Key was already used with a different request body. "
            "Use a new key for a new request.",
            details={"idempotency_key": record.key},
        )
    return MeterResult(record.response_status, record.response_body, replayed=True)


def record(session: Session, tenant_id: uuid.UUID, idempotency_key: str, fingerprint: str,
           tokens: TokenUsage, now: datetime) -> MeterResult:
    """One transaction: lock -> replay? -> quota -> insert events -> save response -> commit."""
    try:
        # 1. queue behind any other in-flight request of this tenant
        tenant = tenants.lock(session, tenant_id)

        # 2. seen this key before? return the stored response. This runs BEFORE the
        #    quota check on purpose: a retry of a request that succeeded at exactly
        #    1000/1000 must get its original 200, not a 429.
        existing = idempotency.get(session, tenant_id, idempotency_key)
        if existing is not None:
            result = _replay_or_conflict(existing, fingerprint)
            session.rollback()  # release the lock; nothing to write
            return result

        # 3. quota (raises 402/429; the session is rolled back by get_session)
        plan = plans.get(session, tenant.plan_id)
        start, end = current_period(now)
        used = usage_events.sum_for_period(session, tenant_id, start, end)
        requested = {API_CALL: 1, AI_TOKENS: tokens.quota_tokens}
        quota.assert_billable(tenant.status, plan, used, requested, now)

        # 4. the usage events
        api_event_id, token_event_id = usage_events.insert_request_events(
            session, tenant_id, idempotency_key, tokens, occurred_at=now)

        # 5. the response, stored so a retry can mirror it
        ai_cost = token_cost_micros(tokens)
        call_cost = api_call_cost_micros(1)
        limits = quota.limits_for(plan)
        body = {
            "idempotency_key": idempotency_key,
            "tenant_id": str(tenant_id),
            "recorded_at": now.isoformat(),
            "output": "(simulated AI response — no model was called)",
            "event_ids": {API_CALL: api_event_id, AI_TOKENS: token_event_id},
            "tokens": {
                "input": tokens.input_tokens,
                "cached_input": tokens.cached_input_tokens,
                "fresh_input": tokens.fresh_input_tokens,
                "output": tokens.output_tokens,
                "reasoning": tokens.reasoning_tokens,
                "billable_output": tokens.billable_output_tokens,
                "counted_against_quota": tokens.quota_tokens,
            },
            "cost": {
                "api_call_micros": call_cost,
                "ai_tokens_micros": ai_cost,
                "total_micros": call_cost + ai_cost,
                "total_usd": format_usd(call_cost + ai_cost),
            },
            "usage_after": {
                "plan": plan.id,
                "api_calls": {"used": used[API_CALL] + 1, "limit": limits[API_CALL]},
                "ai_tokens": {"used": used[AI_TOKENS] + tokens.quota_tokens, "limit": limits[AI_TOKENS]},
            },
        }
        idempotency.save(session, tenant_id, idempotency_key, fingerprint, 200, body)
        session.commit()
        return MeterResult(200, body, replayed=False)

    except IntegrityError:
        # Belt and braces: only reachable if the lock were bypassed. The unique
        # constraint refused a duplicate — return whatever the winner stored.
        session.rollback()
        existing = idempotency.get(session, tenant_id, idempotency_key)
        if existing is None:
            raise
        return _replay_or_conflict(existing, fingerprint)
