"""GET /usage: roll this month's usage events up into used / limit / cost."""
from dataclasses import asdict
from datetime import datetime

from sqlalchemy.orm import Session

from app.config import API_CALL_PRICE_MICROS, TOKEN_PRICING
from app.models import AI_TOKENS, API_CALL, Tenant
from app.repositories import plans, usage_events
from app.services.periods import current_period
from app.services.pricing import api_call_cost_micros, format_usd, token_cost_micros
from app.services.quota import limits_for


def _meter(used: int, limit: int) -> dict:
    return {"used": used, "limit": limit, "remaining": max(0, limit - used),
            "percent_used": (used * 100) // limit if limit else 0}


def build_usage_report(session: Session, tenant: Tenant, now: datetime) -> dict:
    plan = plans.get(session, tenant.plan_id)
    start, end = current_period(now)
    used = usage_events.sum_for_period(session, tenant.id, start, end)
    tokens = usage_events.token_breakdown(session, tenant.id, start, end)
    limits = limits_for(plan)

    # Cost is computed from the month's SUMMED token categories — one rounding
    # step — not by adding up per-request costs that were each rounded.
    ai_cost = token_cost_micros(tokens)
    calls_cost = api_call_cost_micros(used[API_CALL])
    fee = plan.monthly_fee_micros
    total = fee + calls_cost + ai_cost

    return {
        "tenant_id": str(tenant.id),
        "tenant": tenant.name,
        "plan": plan.id,
        "status": tenant.status,
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "api_calls": _meter(used[API_CALL], limits[API_CALL]),
        "ai_tokens": {
            **_meter(used[AI_TOKENS], limits[AI_TOKENS]),
            "breakdown": {
                "input": tokens.input_tokens,
                "cached_input": tokens.cached_input_tokens,
                "fresh_input": tokens.fresh_input_tokens,
                "output": tokens.output_tokens,
                "reasoning": tokens.reasoning_tokens,
                "billable_output": tokens.billable_output_tokens,
            },
        },
        "cost": {
            "plan_fee_micros": fee,
            "api_calls_micros": calls_cost,
            "ai_tokens_micros": ai_cost,
            "total_micros": total,
            "total_usd": format_usd(total),
        },
        # echoed so a reviewer can check the math from this one response
        "pricing": {
            "unit": "micro-USD (1 USD = 1,000,000)",
            "api_call_micros": API_CALL_PRICE_MICROS,
            "tokens_per_million": asdict(TOKEN_PRICING),
            "rules": [
                "fresh_input = input - cached_input",
                "billable_output = output + reasoning",
                "cost = round_half_up((fresh_input*input_rate + cached_input*cached_rate + billable_output*output_rate) / 1,000,000)",
            ],
        },
    }
