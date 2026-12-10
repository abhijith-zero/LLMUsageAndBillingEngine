from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import StripeEvent


def insert_if_new(session: Session, event: dict) -> bool:
    """INSERT ... ON CONFLICT (id) DO NOTHING.
    True = first time we see this Stripe event id; False = a replay/duplicate."""
    stmt = (pg_insert(StripeEvent)
            .values(id=event["id"], type=event["type"], payload=event, status="pending", attempts=0)
            .on_conflict_do_nothing(index_elements=[StripeEvent.id])
            .returning(StripeEvent.id))
    return session.execute(stmt).scalar_one_or_none() is not None


def claim_next(session: Session, now: datetime) -> StripeEvent | None:
    """Oldest event that is ready to process. FOR UPDATE SKIP LOCKED means
    several workers can run side by side without grabbing the same event."""
    return session.execute(
        select(StripeEvent)
        .where(or_(StripeEvent.status == "pending",
                   and_(StripeEvent.status == "retry", StripeEvent.next_attempt_at <= now)))
        .order_by(StripeEvent.received_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
