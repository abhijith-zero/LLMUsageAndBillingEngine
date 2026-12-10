import uuid

from sqlalchemy.orm import Session

from app.models import IdempotencyRecord


def get(session: Session, tenant_id: uuid.UUID, key: str) -> IdempotencyRecord | None:
    return session.get(IdempotencyRecord, (tenant_id, key))


def save(session: Session, tenant_id: uuid.UUID, key: str, request_hash: str,
         status: int, body: dict) -> None:
    session.add(IdempotencyRecord(tenant_id=tenant_id, key=key, request_hash=request_hash,
                                  response_status=status, response_body=body))
    session.flush()
