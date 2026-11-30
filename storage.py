"""Database selection and transaction boundaries for the broker."""

import os
import sqlite3
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parent
MIN_SQLITE = (3, 35, 0)
WRITE_LOCK = 584007129798970153


def database_url(*, create=False):
    mode = os.getenv("BRIEFKEY_MODE", "local")
    if mode == "local":
        path = Path(os.getenv("BRIEFKEY_DB", "briefkey.db")).resolve()
        if create:
            return URL.create("sqlite", database=str(path))
        return URL.create("sqlite", database=path.as_uri(), query={"mode": "rw", "uri": "true"})
    if mode != "enterprise":
        raise RuntimeError("BRIEFKEY_MODE must be local or enterprise")
    try:
        url = make_url(os.getenv("BRIEFKEY_DATABASE_URL", ""))
    except (ArgumentError, ValueError):
        raise RuntimeError("Enterprise mode requires a valid PostgreSQL BRIEFKEY_DATABASE_URL") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or not url.database:
        raise RuntimeError("Enterprise mode requires an explicit PostgreSQL database")
    return url.set(drivername="postgresql+psycopg")


def make_engine(url, *, migration=False):
    try:
        if url.get_backend_name() == "sqlite":
            engine = create_engine(url, poolclass=NullPool, hide_parameters=True)

            @event.listens_for(engine, "connect")
            def enable_foreign_keys(connection, _record):
                connection.execute("PRAGMA foreign_keys = ON")

            return engine
        return create_engine(
            url,
            isolation_level="READ COMMITTED",
            connect_args={"connect_timeout": 5},
            hide_parameters=True,
            **({"poolclass": NullPool} if migration else {"pool_pre_ping": True, "pool_timeout": 5}),
        )
    except ModuleNotFoundError:
        raise RuntimeError("Install the enterprise dependency with uv sync --locked --extra enterprise") from None


@lru_cache(maxsize=1)
def runtime_engine():
    return make_engine(database_url())


@lru_cache(maxsize=256)
def bind_statement(query):
    parts = query.split("?")
    names = tuple(f"p{index}" for index in range(len(parts) - 1))
    sql = parts[0] + "".join(f":{name}{part}" for name, part in zip(names, parts[1:], strict=True))
    return text(sql), names


class Database:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, parameters=()):
        statement, names = bind_statement(query)
        result = self.connection.execute(statement, dict(zip(names, parameters, strict=True)))
        return result.mappings() if result.returns_rows else result


def lock_writes(connection):
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK})


@contextmanager
def database(write=False):
    engine = runtime_engine()
    with engine.begin() as connection:
        if write:
            lock_writes(connection)
        yield Database(connection)


def migration_config():
    return Config(str(ROOT / "alembic.ini"))


def schema_heads():
    return set(ScriptDirectory.from_config(migration_config()).get_heads())


def check_revision(connection):
    expected = schema_heads()
    actual = {row[0] for row in connection.exec_driver_sql("SELECT version_num FROM alembic_version")}
    if actual != expected:
        raise RuntimeError("Briefkey database is behind. Run alembic upgrade head with the same database settings.")


def require_schema():
    engine = runtime_engine()
    if engine.dialect.name == "sqlite" and sqlite3.sqlite_version_info < MIN_SQLITE:
        raise RuntimeError("Briefkey requires SQLite 3.35 or newer")
    try:
        with engine.connect() as connection:
            check_revision(connection)
    except SQLAlchemyError:
        raise RuntimeError(
            "Briefkey database is unavailable or behind. Check the connection and run alembic upgrade head."
        ) from None


def database_ready():
    try:
        with runtime_engine().connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        return True
    except SQLAlchemyError:
        return False
