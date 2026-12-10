from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_tenant
from app.db import get_session
from app.models import Tenant
from app.responses import CanonicalJSONResponse
from app.services.rollup import build_usage_report

router = APIRouter(tags=["usage"])


@router.get("/v1/usage")
@router.get("/usage", include_in_schema=False)
def get_usage(tenant: Tenant = Depends(get_current_tenant), session: Session = Depends(get_session)):
    """This month's used / limit / cost — for the calling tenant only."""
    return CanonicalJSONResponse(build_usage_report(session, tenant, datetime.now(UTC)))
