import os
from collections.abc import Iterator

import psycopg
import pytest

from payout_ledger.db import Connection, connect, migrate

SERVER = os.environ.get("TEST_SERVER", "postgresql://postgres:postgres@127.0.0.1:5432")


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    """A real database for each test process."""
    name = f"payout_ledger_test_{os.getpid()}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f"drop database if exists {name} with (force)")
        admin.execute(f"create database {name}")
        with connect(f"{SERVER}/{name}") as conn:
            migrate(conn)
        yield f"{SERVER}/{name}"
        admin.execute(f"drop database if exists {name} with (force)")


def empty(conn: Connection) -> None:
    """Empty the tables. Only a superuser can switch off the triggers that forbid this."""
    with conn.transaction():
        conn.execute("set local session_replication_role = replica")
        conn.execute(
            """truncate journal_entry, journal_line, invoice, settlement, bank_statement,
                        movement, allocation, request, outbox restart identity"""
        )


@pytest.fixture
def url(database: str) -> str:
    with connect(database) as conn:
        empty(conn)
    return database


@pytest.fixture
def conn(url: str) -> Iterator[Connection]:
    with connect(url) as connection:
        yield connection
