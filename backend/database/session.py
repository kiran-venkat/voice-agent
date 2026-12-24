"""Async SQLAlchemy engine and session factory."""
import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from config import settings
from database.url import normalise_database_url

logger = logging.getLogger(__name__)

_url, _connect_args = normalise_database_url(settings.database_url)
# Serverless (DB_NULL_POOL=true): one connection per session, closed afterwards, so no pooled
# connection outlives a frozen function instance. Long-running processes keep the pool.
_pool_args: dict = (
    {"poolclass": NullPool}
    if settings.db_null_pool
    else {"pool_pre_ping": True, "pool_size": 5, "max_overflow": 10}
)

engine = create_async_engine(
    _url,
    echo=settings.is_development,
    connect_args=_connect_args,
    **_pool_args,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields a DB session and closes it after use."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def create_tables() -> None:
    """Create all tables on startup (dev only — use Alembic in production)."""
    from sqlalchemy import text

    from database.knowledge_models import KNOWLEDGE_MIGRATIONS, KnowledgeBase
    from database.models import Base

    async with engine.begin() as conn:
        # Needs superuser the first time; a no-op once the extension exists.
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(KnowledgeBase.metadata.create_all)
        for statement in KNOWLEDGE_MIGRATIONS:  # idempotent: columns/indexes added later
            await conn.execute(text(statement))
    logger.info("Database tables created")
