"""Database lifetimes. Only explicitly invoked setup creates tables."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from uuid import uuid4

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from src.models import Base


def database_url() -> str:
    url = os.getenv(
        "DATABASE_URL", "postgresql+psycopg://resolve:resolve@localhost:5432/resolveflow"
    )
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


@lru_cache
def engine() -> Engine:
    return create_engine(
        database_url(), pool_pre_ping=True, pool_timeout=5, connect_args={"connect_timeout": 5}
    )


def get_session() -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as session:
        yield session


@contextmanager
def sandbox() -> Iterator[sessionmaker[Session]]:
    """Private schema for each test or benchmark. Never truncate the caller's tables."""
    schema = "rf_" + uuid4().hex
    with engine().begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated = create_engine(database_url(), connect_args={"options": f"-csearch_path={schema}"})
    try:
        with isolated.connect() as conn:
            if conn.scalar(text("SELECT current_schema()")) != schema:
                raise RuntimeError("Database did not select the temporary schema")
        Base.metadata.create_all(isolated)
        yield sessionmaker(isolated, expire_on_commit=False)
    finally:
        isolated.dispose()
        with engine().begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
