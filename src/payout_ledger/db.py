"""Connections, migrations and retries."""

import os
import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import resources
from typing import Any

import psycopg
from psycopg.rows import dict_row

type Row = dict[str, Any]
type Connection = psycopg.Connection[Row]

DEFAULT_URL = "postgresql://postgres:postgres@127.0.0.1:5432/payout_ledger"
MIGRATION_LOCK = 7_244_001


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL)


@contextmanager
def connect(url: str | None = None) -> Iterator[Connection]:
    with psycopg.connect(url or database_url(), autocommit=True, row_factory=dict_row) as conn:
        yield conn


def migrate(conn: Connection) -> list[str]:
    """Apply the migrations that are missing. Safe to start from several processes at once."""
    applied = []
    files = sorted(
        (
            f
            for f in resources.files("payout_ledger.migrations").iterdir()
            if f.name.endswith(".sql")
        ),
        key=lambda f: f.name,
    )
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        conn.execute("create table if not exists migration (name text primary key)")
        done = {row["name"] for row in conn.execute("select name from migration")}
        for file in files:
            if file.name not in done:
                conn.execute(file.read_text("utf-8").encode())
                conn.execute("insert into migration (name) values (%s)", (file.name,))
                applied.append(file.name)
    return applied


class Overtaken(Exception):
    """Another transaction changed what this one had read. Doing it again is safe."""


RETRYABLE = (Overtaken, psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure)


def in_transaction[T](conn: Connection, work: Callable[[], T], attempts: int = 5) -> T:
    """Run work in a transaction, again if it lost a deadlock or was overtaken."""
    for attempt in range(1, attempts + 1):
        try:
            with conn.transaction():
                return work()
        except RETRYABLE:
            if attempt == attempts:
                raise
            time.sleep(random.uniform(0, 0.02 * 2**attempt))
    raise AssertionError("unreachable")
