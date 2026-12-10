import json
import logging

import stripe
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session
from app.errors import ApiError
from app.repositories import stripe_events

router = APIRouter(tags=["stripe"])
log = logging.getLogger("app.webhooks")


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, session: Session = Depends(get_session)):
    """1. verify the signature over the RAW body (forged -> 400, nothing stored)
       2. store the event once, keyed by Stripe's event id (replay -> ignored)
       3. return 200 fast; the background worker applies it"""
    settings = get_settings()
    secret = settings.stripe_webhook_secret.get_secret_value()
    raw = await request.body()  # raw bytes: re-serialised JSON would break the signature
    signature = request.headers.get("stripe-signature")
    if not signature:
        raise ApiError("Missing Stripe-Signature header.", code="invalid_signature")
    if not secret:
        # cannot verify -> must not trust: reject like any other unverifiable event
        log.error("STRIPE_WEBHOOK_SECRET is not configured; rejecting webhook")
        raise ApiError("Webhook signature verification failed (server has no webhook secret configured).",
                       code="invalid_signature")
    try:
        stripe.WebhookSignature.verify_header(raw.decode("utf-8"), signature, secret,
                                              tolerance=settings.webhook_tolerance_seconds)
        event = json.loads(raw)
        event_id, event_type = event["id"], event["type"]
    except (stripe.SignatureVerificationError, UnicodeDecodeError, ValueError, KeyError, TypeError):
        log.warning("rejected webhook with an invalid signature or payload")
        raise ApiError("Webhook signature verification failed.", code="invalid_signature")

    is_new = stripe_events.insert_if_new(session, event)
    session.commit()
    if not is_new:
        log.info("duplicate stripe event %s ignored", event_id)
    return {"received": True, "duplicate": not is_new, "event_id": event_id, "type": event_type}
