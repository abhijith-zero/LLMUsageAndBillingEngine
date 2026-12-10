from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse

from app.api.deps import get_current_tenant
from app.config import get_settings
from app.models import Tenant
from app.schemas import CheckoutResponse
from app.services.checkout import create_checkout_session

router = APIRouter(tags=["billing"])


@router.post("/v1/billing/checkout", response_model=CheckoutResponse)
def start_checkout(tenant: Tenant = Depends(get_current_tenant)):
    """Returns a Stripe (test mode) Checkout URL. Open it, pay with 4242 4242 4242 4242."""
    return create_checkout_session(tenant, get_settings())


@router.get("/billing/success", response_class=HTMLResponse, include_in_schema=False)
def checkout_success():
    return ("<h1>Payment received (test mode)</h1>"
            "<p>Your plan switches to Pro as soon as Stripe's webhook arrives — "
            "check <code>GET /v1/usage</code>.</p>")


@router.get("/billing/cancel", response_class=HTMLResponse, include_in_schema=False)
def checkout_cancel():
    return "<h1>Checkout canceled</h1><p>Nothing was charged. You are still on your current plan.</p>"
