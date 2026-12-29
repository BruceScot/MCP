"""Async SQLAlchemy engine / session factory. SQLite for development, PostgreSQL (+pgvector) in production."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from .config import Settings


class Base(DeclarativeBase):
    pass


class Embedding(TypeDecorator):
    """A float vector: pgvector ``vector(dim)`` on PostgreSQL, JSON elsewhere."""

    impl = JSON
    cache_ok = True

    def __init__(self, dim: int = 1024):
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):  # noqa: D401
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector(self.dim))
        return dialect.type_descriptor(JSON(none_as_null=True))

    def process_result_value(self, value: Any, dialect) -> list[float] | None:
        if value is None:
            return None
        if isinstance(value, str):
            return json.loads(value)
        return [float(x) for x in value]


def is_postgres(engine: AsyncEngine) -> bool:
    return engine.dialect.name == "postgresql"


def make_engine(settings: Settings) -> AsyncEngine:
    url = settings.database_url
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(url, connect_args={"timeout": 30})

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # WAL: readers don't block the worker
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return engine
    return create_async_engine(url, pool_size=10, max_overflow=20, pool_pre_ping=True)


async def init_db(engine: AsyncEngine) -> None:
    from . import models  # noqa: F401 - register tables

    async with engine.begin() as conn:
        if is_postgres(engine):
            import pgvector.sqlalchemy  # noqa: F401 - registers 'vector' for reflection in _add_missing_columns

            await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.run_sync(Base.metadata.create_all)
        added = await conn.run_sync(_add_missing_columns)
    if added:
        import logging

        logging.getLogger("kbe").info("database upgraded, added columns: %s", ", ".join(added))


def _add_missing_columns(sync_conn) -> list[str]:
    """Lightweight forward migration: add new *nullable* columns to existing tables (create_all only makes
    missing tables). Renames, type changes and NOT NULL columns need a real migration (Alembic)."""
    from sqlalchemy import inspect

    insp = inspect(sync_conn)
    added = []
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have or not col.nullable:
                continue
            ddl = col.type.compile(dialect=sync_conn.dialect)
            sync_conn.exec_driver_sql(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}')
            added.append(f"{table.name}.{col.name}")
    return added


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def copy_database(src: AsyncEngine, dst: AsyncEngine, batch: int = 500) -> dict[str, int]:
    """Copy every table from ``src`` into an empty ``dst`` (e.g. local SQLite -> PostgreSQL), keeping ids.
    Both are brought to the current schema first; on PostgreSQL the id sequences are moved past the copied ids."""
    from sqlalchemy import func, select

    await init_db(src)
    await init_db(dst)
    tables = Base.metadata.sorted_tables  # parents before children (foreign keys)
    async with dst.connect() as conn:
        for t in tables:
            if (await conn.execute(select(func.count()).select_from(t))).scalar():
                raise RuntimeError(f"target table {t.name} is not empty: copy only into a new database")
    copied: dict[str, int] = {}
    async with src.connect() as sconn, dst.begin() as dconn:
        for t in tables:
            rows = [dict(r) for r in (await sconn.execute(select(t))).mappings().all()]
            for i in range(0, len(rows), batch):
                await dconn.execute(t.insert(), rows[i : i + batch])
            copied[t.name] = len(rows)
            if is_postgres(dst) and "id" in t.c and t.c.id.autoincrement in (True, "auto") and rows:
                await dconn.exec_driver_sql(
                    f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), (SELECT MAX(id) FROM {t.name}))"
                )
    return copied
