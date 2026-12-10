"""Tests run against a SEPARATE Postgres database (billing_test), never the demo one.
Environment is fixed here, before any app module is imported."""
import hashlib
import hmac
import json
import os
import time
import uuid
from pathlib import Path

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://billing:billing@localhost:5433/billing_test")
os.environ["STRIPE_WEBHOOK_SECRET"] = "whsec_test_secret_for_pytest"
os.environ["STRIPE_PRO_PRICE_ID"] = "price_test_pro"
os.environ["STRIPE_SECRET_KEY"] = "sk_test_dummy_for_pytest"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.repositories import tenants  # noqa: E402
from app.repositories.plans import ensure_plans  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEBHOOK_SECRET = os.environ["STRIPE_WEBHOOK_SECRET"]


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def _clean_db():
    with SessionLocal() as s:
        s.execute(text("TRUNCATE usage_events, idempotency_records, subscriptions, stripe_events, "
                       "job_failures, tenants RESTART IDENTITY CASCADE"))
        ensure_plans(s)
        s.commit()
    yield


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def make_tenant():
    def _make(name: str | None = None, plan: str = "free", status: str = "active"):
        name = name or f"t-{uuid.uuid4().hex[:8]}"
        api_key = f"key-{uuid.uuid4().hex}"
        with SessionLocal() as s:
            t = tenants.create(s, name, api_key, plan_id=plan, status=status)
            s.commit()
            return t.id, api_key
    return _make


def gen_body(**overrides):
    body = {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 50, "reasoning_tokens": 0}
    body.update(overrides)
    return body


def headers(api_key: str, idem_key: str | None = None) -> dict:
    h = {"X-API-Key": api_key}
    if idem_key is not None:
        h["Idempotency-Key"] = idem_key
    return h


def sign(payload: str, secret: str = WEBHOOK_SECRET, timestamp: int | None = None) -> str:
    """Build a Stripe-Signature header exactly the way Stripe does."""
    ts = timestamp or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.{payload}".encode(), hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def post_event(client, event: dict, secret: str = WEBHOOK_SECRET):
    payload = json.dumps(event)
    return client.post("/webhooks/stripe", content=payload,
                       headers={"Stripe-Signature": sign(payload, secret), "Content-Type": "application/json"})
