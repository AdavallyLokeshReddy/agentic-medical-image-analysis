import os
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker


# PostgreSQL connection settings.
# Keep the password outside the source code.
def normalize_database_url(url: str) -> str:
    """Accept Neon/Render URLs and enforce TLS for hosted PostgreSQL."""
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme.startswith("postgresql") and host not in {"", "localhost", "127.0.0.1", "postgres"}:
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query.setdefault("sslmode", "require")
        # Neon pooled endpoints already pool server-side; keep app pool tiny.
        url = urlunparse(parsed._replace(query=urlencode(query)))
    return url


DATABASE_URL = normalize_database_url(os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/agentic_medical_ai",
))

_engine_kwargs = {"pool_pre_ping": True, "pool_recycle": 300}
if DATABASE_URL.startswith("postgresql"):
    _engine_kwargs.update(
        pool_size=int(os.getenv("DB_POOL_SIZE", "2")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "2")),
        pool_timeout=30,
    )
engine = create_engine(DATABASE_URL, **_engine_kwargs)


# Database session factory.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def get_db():
    """
    Provide a database session and close it after use.
    """
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create Lean v1 tables if they do not exist yet."""

    from database.models import Base

    Base.metadata.create_all(bind=engine)

    # Additive migration for databases created before case names existed.
    # create_all() never alters existing tables, so add the nullable
    # column explicitly. Safe to run repeatedly; existing rows get NULL.
    inspector = inspect(engine)
    if "cases" in inspector.get_table_names():
        columns = {c["name"] for c in inspector.get_columns("cases")}
        if "name" not in columns:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE cases ADD COLUMN name VARCHAR(120)")
                )
