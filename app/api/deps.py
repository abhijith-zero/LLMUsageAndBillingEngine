from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.db import get_session
from app.errors import ApiError, Unauthorized
from app.models import Tenant
from app.repositories import tenants


def get_current_tenant(x_api_key: str | None = Header(default=None),
                       session: Session = Depends(get_session)) -> Tenant:
    """The tenant comes ONLY from the API key — never from the request body.
    That is what keeps tenants isolated from each other."""
    if not x_api_key:
        raise Unauthorized("Missing X-API-Key header.")
    tenant = tenants.get_by_api_key(session, x_api_key)
    if tenant is None:
        raise Unauthorized("Invalid API key.")
    return tenant


def require_idempotency_key(idempotency_key: str | None = Header(default=None)) -> str:
    """A billable call without a key can't be made retry-safe, so we refuse it."""
    if idempotency_key is None or not idempotency_key.strip():
        raise ApiError("Billable requests need an Idempotency-Key header (any unique string, e.g. a UUID). "
                       "Send the same key when you retry.", code="idempotency_key_required")
    key = idempotency_key.strip()
    if len(key) > 255:
        raise ApiError("Idempotency-Key must be at most 255 characters.", code="idempotency_key_invalid")
    return key
