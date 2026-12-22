"""Async SQLAlchemy engine and session factory."""
import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.database_url,
    echo=settings.is_development,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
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
