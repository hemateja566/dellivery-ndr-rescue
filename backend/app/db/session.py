"""Database connection and SQLAlchemy base.

Why a separate module: the engine and sessionmaker are created once and shared
across the application. Keeping them here avoids circular imports and makes it
easy to swap in an async engine or a test database later.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session
from app.config import settings


class Base(DeclarativeBase):
    """Base class for all ORM models.

    Using DeclarativeBase (SQLAlchemy 2.0 style) gives us typed models and
    consistent table metadata.
    """
    pass


# Synchronous engine. For the pilot a single writer is fine; the rate limiter
# and action ledger live in the database so coordination works across workers.
# Use Psycopg 3 explicitly instead of SQLAlchemy's default psycopg2 driver.
database_url = settings.database_url

if database_url.startswith("postgresql://"):
    database_url = database_url.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1,
    )
elif database_url.startswith("postgres://"):
    database_url = database_url.replace(
        "postgres://",
        "postgresql+psycopg://",
        1,
    )
elif database_url.startswith("postgresql+psycopg2://"):
    database_url = database_url.replace(
        "postgresql+psycopg2://",
        "postgresql+psycopg://",
        1,
    )

engine = create_engine(
    database_url,
    pool_pre_ping=True,          # recover from dropped DB connections
    pool_recycle=1800,           # recycle connections after 30 min
)

# Session factory: not autocommitting, not autoflushing. Callers manage the
# transaction explicitly (commit/rollback) so write-ahead ledger logic stays
# deterministic.
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db() -> Session:
    """FastAPI dependency that yields a DB session and closes it after the request.

    Use this in route dependencies so every request gets its own session and
    we never leak connections.
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    finally:
        db.close()
