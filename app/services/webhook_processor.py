"""Apply verified Stripe events to our mirror of the tenant's plan/status.

Runs inside the background worker, never on the webhook request path.
Every handler is safe to run twice: it upserts, and it ignores events older
than the newest one already applied (Stripe does not guarantee ordering)."""
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import StripeEvent, Subscription, Tenant
from app.repositories import subscriptions, tenants

log = logging.getLogger("app.webhooks")

PROCESSED, IGNORED = "processed", "ignored"


def _parse_uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _resolve_tenant(session: Session, obj: dict, tenant_id_hint=None) -> Tenant | None:
    """Find our tenant: explicit id (client_reference_id / metadata), then the
    Stripe customer id, then an existing subscription row."""
    for candidate in (tenant_id_hint, (obj.get("metadata") or {}).get("tenant_id")):
        tid = _parse_uuid(candidate)
        if tid and (tenant := tenants.get(session, tid)):
            return tenant
    customer = obj.get("customer")
    if isinstance(customer, str) and (tenant := tenants.get_by_stripe_customer(session, customer)):
        return tenant
    if obj.get("object") == "subscription" and obj.get("id"):
        sub = subscriptions.get_by_stripe_id(session, obj["id"])
        if sub:
            return tenants.get(session, sub.tenant_id)
    return None


def _lock_tenant(session: Session, tenant: Tenant) -> Tenant:
    # same row lock the metering path uses, so a plan flip never interleaves with a quota check
    return tenants.lock(session, tenant.id)


def _remember_customer(tenant: Tenant, customer) -> None:
    if isinstance(customer, str) and not tenant.stripe_customer_id:
        tenant.stripe_customer_id = customer


def _get_or_create_sub(session: Session, tenant: Tenant, stripe_sub_id: str, status: str) -> Subscription:
    return subscriptions.get_by_stripe_id(session, stripe_sub_id) or subscriptions.create(
        session, tenant.id, stripe_sub_id, status)


def _price_id(sub_obj: dict) -> str | None:
    items = ((sub_obj.get("items") or {}).get("data")) or []
    return ((items[0].get("price") or {}).get("id")) if items else None


def _period_end(sub_obj: dict) -> datetime | None:
    ts = sub_obj.get("current_period_end")
    if ts is None:  # newer Stripe API versions keep it on the subscription item
        items = ((sub_obj.get("items") or {}).get("data")) or []
        ts = items[0].get("current_period_end") if items else None
    return datetime.fromtimestamp(ts, tz=UTC) if isinstance(ts, int) else None


def apply_subscription_state(tenant: Tenant, stripe_status: str, price_id: str | None) -> None:
    """Map Stripe's subscription status onto our tenant:
         active / trialing           -> Pro, active
         past_due / unpaid           -> Pro, but payment-blocked (402)
         canceled / incomplete_expired -> back to Free
         incomplete (payment pending) -> no change yet"""
    pro_price = get_settings().stripe_pro_price_id
    is_pro_price = (not pro_price) or (price_id is None) or (price_id == pro_price)
    if stripe_status in ("active", "trialing"):
        tenant.plan_id = "pro" if is_pro_price else "free"
        tenant.status = "active"
    elif stripe_status in ("past_due", "unpaid"):
        tenant.plan_id = "pro"
        tenant.status = stripe_status
    elif stripe_status in ("canceled", "incomplete_expired"):
        tenant.plan_id = "free"
        tenant.status = "active"


def handle_checkout_completed(session: Session, obj: dict, event_created: int) -> str:
    if obj.get("mode") != "subscription":
        return IGNORED
    tenant = _resolve_tenant(session, obj, tenant_id_hint=obj.get("client_reference_id"))
    if tenant is None:
        log.warning("checkout.session.completed for unknown tenant (session %s) — ignored", obj.get("id"))
        return IGNORED
    tenant = _lock_tenant(session, tenant)
    _remember_customer(tenant, obj.get("customer"))

    if obj.get("payment_status") not in ("paid", "no_payment_required"):
        return PROCESSED  # nothing paid yet; subscription events will follow
    stripe_sub_id = obj.get("subscription")
    if not isinstance(stripe_sub_id, str):
        return IGNORED

    sub = _get_or_create_sub(session, tenant, stripe_sub_id, "active")
    if sub.last_event_created > event_created:
        return PROCESSED  # a newer subscription event already set the truth
    sub.status = "active"
    sub.last_event_created = event_created
    apply_subscription_state(tenant, "active", None)
    return PROCESSED


def handle_subscription_changed(session: Session, sub_obj: dict, event_created: int) -> str:
    """customer.subscription.created / .updated"""
    tenant = _resolve_tenant(session, sub_obj)
    if tenant is None:
        log.warning("subscription %s has no matching tenant — ignored", sub_obj.get("id"))
        return IGNORED
    tenant = _lock_tenant(session, tenant)
    _remember_customer(tenant, sub_obj.get("customer"))

    sub = _get_or_create_sub(session, tenant, sub_obj["id"], sub_obj.get("status", "unknown"))
    if event_created < sub.last_event_created:
        log.info("stale event for subscription %s (created %s < %s) — ignored",
                 sub_obj["id"], event_created, sub.last_event_created)
        return IGNORED
    sub.status = sub_obj.get("status", sub.status)
    sub.stripe_price_id = _price_id(sub_obj)
    sub.current_period_end = _period_end(sub_obj)
    sub.last_event_created = event_created
    apply_subscription_state(tenant, sub.status, sub.stripe_price_id)
    return PROCESSED


def handle_subscription_deleted(session: Session, sub_obj: dict, event_created: int) -> str:
    tenant = _resolve_tenant(session, sub_obj)
    if tenant is None:
        return IGNORED
    tenant = _lock_tenant(session, tenant)
    sub = _get_or_create_sub(session, tenant, sub_obj["id"], "canceled")
    sub.status = "canceled"
    sub.last_event_created = max(sub.last_event_created, event_created)  # deletion is final
    apply_subscription_state(tenant, "canceled", None)
    return PROCESSED


def process_event(session: Session, event_row: StripeEvent) -> str:
    payload = event_row.payload
    obj = (payload.get("data") or {}).get("object") or {}
    created = int(payload.get("created") or 0)
    if event_row.type == "checkout.session.completed":
        return handle_checkout_completed(session, obj, created)
    if event_row.type in ("customer.subscription.created", "customer.subscription.updated"):
        return handle_subscription_changed(session, obj, created)
    if event_row.type == "customer.subscription.deleted":
        return handle_subscription_deleted(session, obj, created)
    return IGNORED
