"""Background job: process verified Stripe events off the request path.

The webhook endpoint only verifies + stores an event (fast 200 for Stripe).
This worker applies it, with retries (exponential backoff) and a failure
alert after the last attempt. Run it with:  python -m app.worker
"""
import json
import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import SessionLocal
from app.models import JobFailure, StripeEvent
from app.repositories import stripe_events
from app.services import webhook_processor

log = logging.getLogger("app.worker")


def alert_failure(session: Session, event: StripeEvent, error: Exception) -> None:
    """The failure alert: a structured ERROR log line (what a log-based alert
    rule / Slack hook would watch) plus a row in job_failures."""
    log.error(json.dumps({"alert": "stripe_event_processing_failed", "event_id": event.id,
                          "event_type": event.type, "attempts": event.attempts,
                          "error": f"{type(error).__name__}: {error}"[:500]}))
    session.add(JobFailure(job="stripe_event_processor", ref_id=event.id,
                           error=f"{type(error).__name__}: {error}"[:2000]))


def process_one(session_factory: sessionmaker = SessionLocal, now: datetime | None = None) -> bool:
    """Claim and process ONE ready event. Returns False when the queue is empty."""
    settings = get_settings()
    now = now or datetime.now(UTC)
    with session_factory() as session:
        event = stripe_events.claim_next(session, now)
        if event is None:
            session.rollback()
            return False
        try:
            with session.begin_nested():  # savepoint: a failing handler leaves no half-applied changes
                outcome = webhook_processor.process_event(session, event)
            event.status = outcome
            event.processed_at = now
            event.last_error = None
            log.info("stripe event %s (%s) -> %s", event.id, event.type, outcome)
        except Exception as exc:  # noqa: BLE001 — any handler failure is retried
            event.attempts += 1
            event.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            if event.attempts >= settings.worker_max_attempts:
                event.status = "failed"
                alert_failure(session, event, exc)
            else:
                event.status = "retry"
                event.next_attempt_at = now + timedelta(seconds=2 ** event.attempts)
                log.warning("stripe event %s failed (attempt %s), retrying", event.id, event.attempts)
        session.commit()
        return True


def run_worker() -> None:
    settings = get_settings()
    log.info("worker started")
    while True:
        try:
            while process_one():
                pass
        except OperationalError:
            log.exception("database unavailable; retrying shortly")
        time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_worker()
