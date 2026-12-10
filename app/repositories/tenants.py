import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Tenant


def hash_api_key(raw_key: str) -> str:
    """We store only the SHA-256 of an API key, never the key itself."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def get_by_api_key(session: Session, raw_key: str) -> Tenant | None:
    return session.execute(
        select(Tenant).where(Tenant.api_key_hash == hash_api_key(raw_key))
    ).scalar_one_or_none()


def get(session: Session, tenant_id: uuid.UUID) -> Tenant | None:
    return session.get(Tenant, tenant_id)


def get_by_name(session: Session, name: str) -> Tenant | None:
    return session.execute(select(Tenant).where(Tenant.name == name)).scalar_one_or_none()


def get_by_stripe_customer(session: Session, customer_id: str) -> Tenant | None:
    return session.execute(
        select(Tenant).where(Tenant.stripe_customer_id == customer_id)
    ).scalar_one_or_none()


def lock(session: Session, tenant_id: uuid.UUID) -> Tenant:
    """SELECT ... FOR UPDATE on the tenant row.

    Every metering request for this tenant queues here, one at a time, until
    the transaction commits. That is what stops two parallel requests at
    999/1000 from both seeing "999" and both being allowed.
    populate_existing=True re-reads the row AFTER the lock is granted, so we see
    the plan/status as they are now, not as they were when auth loaded them."""
    return session.execute(
        select(Tenant).where(Tenant.id == tenant_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one()


def create(session: Session, name: str, raw_api_key: str, plan_id: str = "free", status: str = "active") -> Tenant:
    tenant = Tenant(id=uuid.uuid4(), name=name, api_key_hash=hash_api_key(raw_api_key),
                    plan_id=plan_id, status=status)
    session.add(tenant)
    session.flush()
    return tenant
