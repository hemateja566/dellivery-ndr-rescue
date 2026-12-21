"""FastAPI application factory.

Wires together routers, middleware, startup/shutdown lifespan events and the
shared rate-limiter / action-ledger coordination. Kept small so each concern
lives in its route module under app/api/.
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.session import engine, Base


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown.

    In development we create tables automatically. In production you should run
    `alembic upgrade head` as a controlled release step instead.
    """
    # Create tables (dev convenience). Alembic migrations are the source of
    # truth for production schema changes.
    Base.metadata.create_all(bind=engine)
    yield
    # Shutdown: nothing to close for now (TMS client closed per-request).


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

    from app.api import health, eval as eval_api, shipments, conversations, operators, metrics

    app.include_router(health.router)
    app.include_router(eval_api.router, prefix="/api/eval")
    app.include_router(shipments.router, prefix="/api")
    app.include_router(conversations.router, prefix="/api")
    app.include_router(operators.router, prefix="/api")
    app.include_router(metrics.router, prefix="/api")

    return app


app = create_app()
