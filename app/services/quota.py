"""Quota rules. Decided in exactly one place.

Boundary rule:  allowed  <=>  used + requested <= limit
  999 used, 1 requested, limit 1000  -> allowed (lands exactly on 1000)
 1000 used, 1 requested, limit 1000  -> 429

402 vs 429:
  402 Payment Required  — the tenant's paid subscription is past_due / unpaid.
                          Nothing is billable until payment is fixed.
  429 Too Many Requests — this month's quota is used up. Retry-After says when it resets.
"""
from dataclasses import dataclass
from datetime import datetime

from app.errors import PaymentRequired, QuotaExceeded
from app.models import AI_TOKENS, API_CALL, Plan
from app.services.periods import current_period, seconds_until_reset

PAYMENT_BLOCKED_STATUSES = {"past_due", "unpaid"}
LABELS = {API_CALL: "API call", AI_TOKENS: "AI token"}


@dataclass(frozen=True)
class QuotaDecision:
    usage_type: str
    used: int
    requested: int
    limit: int

    @property
    def allowed(self) -> bool:
        return self.used + self.requested <= self.limit

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)


def check_quota(usage_type: str, used: int, requested: int, limit: int) -> QuotaDecision:
    return QuotaDecision(usage_type=usage_type, used=used, requested=requested, limit=limit)


def limits_for(plan: Plan) -> dict[str, int]:
    return {API_CALL: plan.api_call_limit, AI_TOKENS: plan.token_limit}


def assert_billable(tenant_status: str, plan: Plan, used: dict[str, int], requested: dict[str, int],
                    now: datetime, upgrade_hint: str = "POST /v1/billing/checkout") -> None:
    """Raises PaymentRequired (402) or QuotaExceeded (429); returns None if allowed."""
    if tenant_status in PAYMENT_BLOCKED_STATUSES:
        raise PaymentRequired(
            f"Your '{plan.id}' subscription payment is {tenant_status}. Billable requests are paused "
            f"until the payment succeeds — update your payment method in Stripe, then retry.",
            details={"subscription_status": tenant_status, "plan": plan.id},
        )

    _, resets_at = current_period(now)
    limits = limits_for(plan)
    for usage_type in (API_CALL, AI_TOKENS):
        decision = check_quota(usage_type, used.get(usage_type, 0), requested.get(usage_type, 0), limits[usage_type])
        if decision.allowed:
            continue
        message = (f"Monthly {LABELS[usage_type]} quota exceeded on the '{plan.id}' plan: "
                   f"{decision.used:,} used + {decision.requested:,} requested would exceed the limit of "
                   f"{decision.limit:,}. Nothing was recorded. The quota resets at {resets_at.isoformat()}.")
        details = {"usage_type": usage_type, "used": decision.used, "requested": decision.requested,
                   "limit": decision.limit, "remaining": decision.remaining, "plan": plan.id,
                   "resets_at": resets_at.isoformat()}
        if plan.id == "free":
            message += f" Need more? Upgrade to Pro: {upgrade_hint}."
            details["upgrade"] = upgrade_hint
        raise QuotaExceeded(message, details=details, headers={"Retry-After": str(seconds_until_reset(now))})
