from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import PLANS
from app.models import Plan


def ensure_plans(session: Session) -> None:
    """Upsert the plans table from the pinned constants in config.py, so the
    config is the single source of truth for limits and fees."""
    for spec in PLANS.values():
        values = dict(name=spec.name, api_call_limit=spec.api_call_limit,
                      token_limit=spec.token_limit, monthly_fee_micros=spec.monthly_fee_micros)
        stmt = pg_insert(Plan).values(id=spec.id, **values).on_conflict_do_update(
            index_elements=[Plan.id], set_=values)
        session.execute(stmt)


def get(session: Session, plan_id: str) -> Plan:
    plan = session.get(Plan, plan_id)
    if plan is None:
        raise LookupError(f"plan {plan_id!r} is missing — run the seed step")
    return plan
