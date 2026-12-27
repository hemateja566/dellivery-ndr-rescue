"""FastAPI application factory.

Wires together routers, middleware, startup/shutdown lifespan events and the
shared rate-limiter / action-ledger coordination. Kept small so each concern
lives in its route module under app/api/.
"""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.session import engine, Base, SessionLocal

logger = logging.getLogger("dellivery")
logging.getLogger("httpx").setLevel(logging.WARNING)


def _tick(poll: bool):
    from app.services.intake import sync_ndr
    from app.services.reminders import run_due_reminders
    with SessionLocal() as db:
        run_due_reminders(db)
        if poll:
            sync_ndr(db)


async def _worker():
    """Reminders every minute; NDR polling when NDR_POLL_SECONDS > 0."""
    next_poll = 0.0
    while True:
        poll = settings.ndr_poll_seconds > 0 and time.monotonic() >= next_poll
        if poll:
            next_poll = time.monotonic() + settings.ndr_poll_seconds
        try:
            await asyncio.to_thread(_tick, poll)
        except Exception as exc:
            logger.warning("background job failed: %s", type(exc).__name__)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown.

    In development we create tables automatically. In production you should run
    `alembic upgrade head` as a controlled release step instead.
    """
    # Create tables (dev convenience). Alembic migrations are the source of
    # truth for production schema changes.
    Base.metadata.create_all(bind=engine)
    task = asyncio.create_task(_worker())
    yield
    task.cancel()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Dellivery NDR Rescue",
        description="Multilingual WhatsApp-style delivery rescue agent with TMS integration.",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    from app.api import health, eval as eval_api, shipments, conversations, operators, metrics, brands
    from app.api.deps import require_ops

    app.include_router(health.router)
    app.include_router(eval_api.router, prefix="/api/eval")
    ops = [Depends(require_ops)]
    for module in (shipments, conversations, operators, metrics, brands):
        app.include_router(module.router, prefix="/api", dependencies=ops)

    @app.post("/api/ndr/sync", dependencies=ops)
    def sync():
        from app.services.intake import sync_ndr
        with SessionLocal() as db:
            return sync_ndr(db)

    return app


app = create_app()
