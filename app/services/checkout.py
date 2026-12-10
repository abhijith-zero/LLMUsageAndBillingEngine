"""Start a Stripe Checkout (test mode) for the Pro plan.

We do NOT change the tenant's plan here. Payment truth lives at Stripe; the
plan only changes when a signed webhook tells us the payment went through."""
import stripe

from app.config import Settings
from app.errors import Conflict, ServiceUnavailable
from app.models import Tenant


def create_checkout_session(tenant: Tenant, settings: Settings) -> dict:
    secret_key = settings.stripe_secret_key.get_secret_value()
    if not secret_key or not settings.stripe_pro_price_id:
        raise ServiceUnavailable("Stripe is not configured: set STRIPE_SECRET_KEY and STRIPE_PRO_PRICE_ID in .env.")
    if not secret_key.startswith("sk_test_"):
        raise ServiceUnavailable("Refusing to run: only Stripe TEST mode keys (sk_test_...) are allowed.")
    if tenant.plan_id == "pro" and tenant.status == "active":
        raise Conflict("This tenant is already on an active Pro subscription.")

    tenant_id = str(tenant.id)
    params = dict(
        api_key=secret_key,
        mode="subscription",
        line_items=[{"price": settings.stripe_pro_price_id, "quantity": 1}],
        # tenant id travels on BOTH the session and the subscription, so every later
        # event (subscription.updated/deleted) can be matched to the tenant
        client_reference_id=tenant_id,
        metadata={"tenant_id": tenant_id},
        subscription_data={"metadata": {"tenant_id": tenant_id}},
        success_url=f"{settings.app_base_url}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{settings.app_base_url}/billing/cancel",
    )
    if tenant.stripe_customer_id:
        params["customer"] = tenant.stripe_customer_id
    session = stripe.checkout.Session.create(**params)
    return {"checkout_url": session.url, "session_id": session.id}
