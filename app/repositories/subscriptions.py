import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Subscription


def get_by_stripe_id(session: Session, stripe_subscription_id: str) -> Subscription | None:
    return session.execute(
        select(Subscription).where(Subscription.stripe_subscription_id == stripe_subscription_id)
        .with_for_update()
    ).scalar_one_or_none()


def create(session: Session, tenant_id: uuid.UUID, stripe_subscription_id: str, status: str) -> Subscription:
    sub = Subscription(tenant_id=tenant_id, stripe_subscription_id=stripe_subscription_id,
                       status=status, last_event_created=0)
    session.add(sub)
    session.flush()
    return sub


def latest_for_tenant(session: Session, tenant_id: uuid.UUID) -> Subscription | None:
    return session.execute(
        select(Subscription).where(Subscription.tenant_id == tenant_id)
        .order_by(Subscription.updated_at.desc()).limit(1)
    ).scalar_one_or_none()
