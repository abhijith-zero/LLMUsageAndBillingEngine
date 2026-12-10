from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_tenant, require_idempotency_key
from app.db import get_session
from app.models import Tenant
from app.responses import CanonicalJSONResponse
from app.schemas import GenerateRequest
from app.services import metering
from app.services.pricing import TokenUsage

router = APIRouter(tags=["metering"])


@router.post("/v1/generate")
@router.post("/generate", include_in_schema=False)
def generate(body: GenerateRequest,
             tenant: Tenant = Depends(get_current_tenant),
             idempotency_key: str = Depends(require_idempotency_key),
             session: Session = Depends(get_session)):
    """The dummy billable endpoint: 1 API call + the reported (simulated) AI tokens."""
    tokens = TokenUsage(input_tokens=body.input_tokens, cached_input_tokens=body.cached_input_tokens,
                        output_tokens=body.output_tokens, reasoning_tokens=body.reasoning_tokens)
    fingerprint = metering.request_fingerprint("POST", "/v1/generate", body.model_dump())
    result = metering.record(session, tenant.id, idempotency_key, fingerprint, tokens, now=datetime.now(UTC))
    return CanonicalJSONResponse(result.body, status_code=result.status_code,
                                 headers={"Idempotent-Replayed": "true" if result.replayed else "false"})
