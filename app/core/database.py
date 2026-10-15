# ============================================
# SQLAlchemy DB 연결 및 세션 관리
# PostgreSQL / Supabase
# Sync + Async 지원
# ============================================

import logging
import time

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import (
    sessionmaker,
    declarative_base,
)

from app.core.config import settings


# ============================================
# 1. DB 연결 풀 설정
# ============================================

logger = logging.getLogger(__name__)

DB_SYNC_POOL_SIZE = settings.DB_SYNC_POOL_SIZE
DB_SYNC_MAX_OVERFLOW = settings.DB_SYNC_MAX_OVERFLOW
DB_ASYNC_POOL_SIZE = settings.DB_ASYNC_POOL_SIZE
DB_ASYNC_MAX_OVERFLOW = settings.DB_ASYNC_MAX_OVERFLOW
DB_POOL_TIMEOUT = settings.DB_POOL_TIMEOUT_SECONDS
DB_POOL_RECYCLE = settings.DB_POOL_RECYCLE_SECONDS
DB_CONNECTION_HOLD_WARNING = settings.DB_CONNECTION_HOLD_WARNING_SECONDS


# ============================================
# 2. Async DB URL 변환
# psycopg2 -> asyncpg
# ============================================

def build_async_database_url(database_url: str) -> str:

    url = make_url(database_url)

    if url.get_backend_name() != "postgresql":
        raise ValueError(
            "Async database access currently requires PostgreSQL."
        )

    query = dict(url.query)

    sslmode = query.pop("sslmode", None)

    if sslmode and "ssl" not in query:
        query["ssl"] = sslmode

    return url.set(
        drivername="postgresql+asyncpg",
        query=query,
    ).render_as_string(hide_password=False)


# ============================================
# 3. 동기 DB 엔진
# ============================================

engine = create_engine(
    settings.DATABASE_URL,

    pool_size=DB_SYNC_POOL_SIZE,
    max_overflow=DB_SYNC_MAX_OVERFLOW,
    pool_timeout=DB_POOL_TIMEOUT,
    pool_recycle=DB_POOL_RECYCLE,
    pool_pre_ping=True,
)


# ============================================
# 4. 동기 DB 세션
# ============================================

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


# ============================================
# 5. 비동기 DB 엔진
# ============================================

async_engine = create_async_engine(
    build_async_database_url(settings.DATABASE_URL),

    pool_size=DB_ASYNC_POOL_SIZE,
    max_overflow=DB_ASYNC_MAX_OVERFLOW,
    pool_timeout=DB_POOL_TIMEOUT,
    pool_recycle=DB_POOL_RECYCLE,
    pool_pre_ping=True,
)


# ============================================
# 6. 비동기 DB 세션
# ============================================

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


def _install_pool_monitor(monitored_engine, label: str) -> None:
    @event.listens_for(monitored_engine, "checkout")
    def record_checkout(dbapi_connection, connection_record, connection_proxy):
        connection_record.info["checked_out_at"] = time.monotonic()
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "%s DB connection checked out; %s",
                label,
                monitored_engine.pool.status(),
            )

    @event.listens_for(monitored_engine, "checkin")
    def record_checkin(dbapi_connection, connection_record):
        checked_out_at = connection_record.info.pop("checked_out_at", None)
        if checked_out_at is None:
            return

        held_seconds = time.monotonic() - checked_out_at
        if held_seconds >= DB_CONNECTION_HOLD_WARNING:
            logger.warning(
                "%s DB connection held for %.3fs; %s",
                label,
                held_seconds,
                monitored_engine.pool.status(),
            )
        elif logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "%s DB connection checked in; %s",
                label,
                monitored_engine.pool.status(),
            )


_install_pool_monitor(engine, "sync")
_install_pool_monitor(async_engine.sync_engine, "async")


# ============================================
# 7. SQLAlchemy Base
# ============================================

Base = declarative_base()


# ============================================
# 8. 동기 DB 의존성
# ============================================

def get_db():

    db = SessionLocal()
    started_at = time.monotonic()

    try:
        yield db

    except SQLAlchemyTimeoutError:
        logger.exception("Sync DB pool checkout timed out; %s", engine.pool.status())
        raise

    finally:
        db.close()
        elapsed = time.monotonic() - started_at
        if elapsed >= DB_CONNECTION_HOLD_WARNING:
            logger.warning(
                "Sync DB session remained open for %.3fs; %s",
                elapsed,
                engine.pool.status(),
            )


# ============================================
# 9. 비동기 DB 의존성
# ============================================

async def get_async_db():

    started_at = time.monotonic()
    try:
        async with AsyncSessionLocal() as db:
            yield db
    except SQLAlchemyTimeoutError:
        logger.exception(
            "Async DB pool checkout timed out; %s",
            async_engine.sync_engine.pool.status(),
        )
        raise
    finally:
        elapsed = time.monotonic() - started_at
        if elapsed >= DB_CONNECTION_HOLD_WARNING:
            logger.warning(
                "Async DB session remained open for %.3fs; %s",
                elapsed,
                async_engine.sync_engine.pool.status(),
            )


# ============================================
# 10. DB 연결 풀 종료
# ============================================

async def close_database_connections():

    await async_engine.dispose()
    engine.dispose()
