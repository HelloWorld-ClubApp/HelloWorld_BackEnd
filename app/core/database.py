# ============================================
# SQLAlchemy DB 연결 및 세션 관리
# PostgreSQL / Supabase
# Sync + Async 지원
# ============================================

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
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

# Supabase Session Pooler 최대 연결 수 15개
# 다른 서버 및 DB 관리 도구의 연결도 고려해
# 단일 서버 프로세스에서 최대 4개만 사용
DB_POOL_SIZE = 2
DB_MAX_OVERFLOW = 0
DB_POOL_TIMEOUT = 10
DB_POOL_RECYCLE = 300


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

    pool_size=DB_POOL_SIZE,
    max_overflow=DB_MAX_OVERFLOW,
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

    pool_size=DB_POOL_SIZE,
    max_overflow=DB_MAX_OVERFLOW,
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


# ============================================
# 7. SQLAlchemy Base
# ============================================

Base = declarative_base()


# ============================================
# 8. 동기 DB 의존성
# ============================================

def get_db():

    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()


# ============================================
# 9. 비동기 DB 의존성
# ============================================

async def get_async_db():

    async with AsyncSessionLocal() as db:
        yield db


# ============================================
# 10. DB 연결 풀 종료
# ============================================

async def close_database_connections():

    await async_engine.dispose()
    engine.dispose()