import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import billing, generate, health, usage, webhooks
from app.db import SessionLocal
from app.errors import install_error_handlers
from app.repositories.plans import ensure_plans

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # keep the plans table in step with the pinned constants in config.py
    try:
        with SessionLocal() as session:
            ensure_plans(session)
            session.commit()
    except Exception:  # noqa: BLE001 — /health will report the DB problem
        log.exception("could not sync plans at startup")
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="Usage Metering & Billing Engine", version="1.0.0", lifespan=lifespan)
    install_error_handlers(app)
    for module in (health, generate, usage, billing, webhooks):
        app.include_router(module.router)
    return app


app = create_app()
