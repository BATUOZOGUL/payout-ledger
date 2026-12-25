"""The HTTP interface. Every change needs an Idempotency-Key and is signed with a name."""

import os
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from . import (
    allocations,
    audit,
    invoices,
    journal,
    matching,
    requests,
    settlements,
    statements,
)
from .db import Connection, database_url
from .problems import NotFound, Problem

MAX_FILE = 20_000_000


class Unauthorised(Problem):
    status = 401


class TooLarge(Problem):
    status = 413


class NewInvoice(BaseModel):
    number: str
    customer: str = Field(min_length=1, max_length=200)
    cents: int = Field(gt=0, lt=10**12)
    issued_on: date


class NewTarget(BaseModel):
    kind: Literal["invoice", "settlement"]
    id: int
    cents: int


class NewAllocation(BaseModel):
    targets: list[NewTarget] = Field(min_length=1, max_length=100)


def read_tokens(text: str) -> dict[str, str]:
    """Read "name:token,name:token". There is no default: without tokens nobody gets in."""
    tokens = {}
    for pair in filter(None, text.split(",")):
        name, _, token = pair.strip().partition(":")
        if not name or len(token) < 16:
            raise ValueError("LEDGER_TOKENS needs name:token pairs with tokens of 16+ characters")
        tokens[token] = name
    return tokens


def create_app(url: str | None = None, tokens: dict[str, str] | None = None) -> FastAPI:
    known = read_tokens(os.environ.get("LEDGER_TOKENS", "")) if tokens is None else tokens
    pool = ConnectionPool(
        url or database_url(),
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        pool.open()
        yield
        pool.close()

    app = FastAPI(title="Payout ledger", lifespan=lifespan)

    @app.exception_handler(Problem)
    async def on_problem(_: Request, problem: Problem) -> JSONResponse:
        return JSONResponse({"code": problem.code, "detail": problem.detail}, problem.status)

    def connection() -> Iterator[Connection]:
        with pool.connection() as conn:
            yield conn  # type: ignore[misc]

    def actor(authorization: Annotated[str, Header()] = "") -> str:
        given = authorization.removeprefix("Bearer ").encode()
        name = None
        for token, owner in known.items():  # look at all of them, so the time tells nothing
            if secrets.compare_digest(token.encode(), given):
                name = owner
        if name is None:
            raise Unauthorised("unauthorised", "A valid token is needed.")
        return name

    async def file(request: Request) -> bytes:
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_FILE:
                raise TooLarge("too_large", f"A file can have at most {MAX_FILE} bytes.")
        return bytes(data)

    Conn = Annotated[Connection, Depends(connection)]
    Actor = Annotated[str, Depends(actor)]
    Key = Annotated[str, Header(alias="Idempotency-Key")]
    File = Annotated[bytes, Depends(file)]

    def answer(
        conn: Connection, key: str, parts: list[str | bytes], work: Callable[[], requests.Answer]
    ) -> Response:
        (status, body), repeated = requests.once(conn, key, requests.fingerprint(*parts), work)
        headers = {"Idempotency-Replayed": "true"} if repeated else None
        return JSONResponse(body, status, headers)

    @app.post("/api/invoices")
    def add_invoice(body: NewInvoice, conn: Conn, who: Actor, key: Key) -> Response:
        def work() -> requests.Answer:
            id = invoices.create(conn, body.number, body.customer, body.cents, body.issued_on, who)
            return 201, {"id": id}

        return answer(conn, key, [who, "invoice", body.model_dump_json()], work)

    @app.post("/api/statements")
    def add_statement(data: File, conn: Conn, who: Actor, key: Key) -> Response:
        def work() -> requests.Answer:
            id, new = statements.import_statement(conn, data, who)
            return 201 if new else 200, {"id": id, "new": new}

        return answer(conn, key, [who, "statement", data], work)

    @app.post("/api/settlements/{provider}")
    def add_settlement(provider: str, data: File, conn: Conn, who: Actor, key: Key) -> Response:
        def work() -> requests.Answer:
            id, new = settlements.import_report(conn, provider, data, who)
            return 201 if new else 200, {"id": id, "new": new}

        return answer(conn, key, [who, "settlement", provider, data], work)

    @app.post("/api/movements/{movement_id}/allocations")
    def add_allocation(
        movement_id: int, body: NewAllocation, conn: Conn, who: Actor, key: Key
    ) -> Response:
        targets = [allocations.Target(t.kind, t.id, t.cents) for t in body.targets]

        def work() -> requests.Answer:
            return 201, {"ids": allocations.allocate(conn, movement_id, targets, who)}

        parts: list[str | bytes] = [who, "allocate", str(movement_id), body.model_dump_json()]
        return answer(conn, key, parts, work)

    @app.post("/api/allocations/{allocation_id}/reversal")
    def reverse_allocation(allocation_id: int, conn: Conn, who: Actor, key: Key) -> Response:
        def work() -> requests.Answer:
            return 201, {"id": allocations.reverse(conn, allocation_id, who)}

        return answer(conn, key, [who, "reverse", str(allocation_id)], work)

    @app.get("/api/movements")
    def list_movements(
        conn: Conn,
        _: Actor,
        state: Literal["review", "waiting", "explained"] = "review",
        after: int = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        where = {
            "review": "review_reason is not null",
            "waiting": "examined_at is null",
            "explained": "allocated_cents = cents",
        }[state]
        rows = conn.execute(
            f"""select id, kind, booked_on, cents, allocated_cents, counterparty, reference,
                       review_reason
                from movement where not void and {where} and id > %s
                order by id limit %s""".encode(),
            (after, limit),
        ).fetchall()
        return {"items": rows, "next": rows[-1]["id"] if len(rows) == limit else None}

    @app.get("/api/movements/{movement_id}")
    def show_movement(movement_id: int, conn: Conn, _: Actor) -> dict[str, Any]:
        movement = conn.execute(
            """select id, kind, source, booked_on, cents, allocated_cents, counterparty, reference,
                      review_reason, void, settlement_id
               from movement where id = %s""",
            (movement_id,),
        ).fetchone()
        if not movement:
            raise NotFound("unknown_movement", f"There is no movement {movement_id}.")
        done = conn.execute(
            """select a.id, a.cents, a.reverses, e.actor, e.created_at,
                      coalesce(i.number, s.batch) as number,
                      case when a.invoice_id is null then 'settlement' else 'invoice' end as kind,
                      a.reverses is not null or exists (
                          select from allocation r where r.reverses = a.id) as closed
               from allocation a join journal_entry e on e.id = a.entry_id
               left join invoice i on i.id = a.invoice_id
               left join settlement s on s.id = a.settlement_id
               where a.movement_id = %s order by a.id""",
            (movement_id,),
        ).fetchall()
        trail = conn.execute(
            """select e.id, e.source, e.actor, e.occurred_on, e.reverses,
                      json_agg(json_build_object('account', l.account, 'name', c.name,
                                                 'cents', l.cents) order by l.id) as lines
               from journal_entry e
               join journal_line l on l.entry_id = e.id join account c on c.code = l.account
               where e.source = %(source)s
                  or e.id = (select entry_id from settlement where id = %(settlement_id)s)
                  or e.id in (select entry_id from allocation where movement_id = %(id)s)
               group by e.id order by e.id""",
            movement,
        ).fetchall()
        left = movement["cents"] - movement["allocated_cents"]
        hints = matching.suggestions(conn, movement) if left and not movement["void"] else []
        return {"movement": movement, "allocations": done, "trail": trail, "suggestions": hints}

    @app.get("/api/invoices")
    def find_invoices(
        conn: Conn, _: Actor, q: Annotated[str, Query(min_length=2, max_length=60)]
    ) -> dict[str, Any]:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = conn.execute(
            """select 'invoice' as kind, id, number, customer as party,
                      cents - paid_cents as open_cents, cents as total_cents
               from invoice where paid_cents < cents and (number ilike %s or customer ilike %s)
               order by number limit 20""",
            (like, like),
        ).fetchall()
        return {"items": rows}

    @app.get("/api/overview")
    def overview(conn: Conn, _: Actor) -> dict[str, Any]:
        counts = conn.execute(
            """select count(*) filter (where review_reason is not null) as review,
                      count(*) filter (where examined_at is null) as waiting,
                      count(*) filter (where allocated_cents = cents) as explained
               from movement where not void"""
        ).fetchone()
        return {
            "accounts": journal.trial_balance(conn),
            "counts": counts,
            "checks": [
                {"name": c.name, "expected": c.expected, "actual": c.actual, "ok": c.ok}
                for c in audit.run(conn)
            ],
        }

    @app.get("/health")
    def health(conn: Conn) -> dict[str, bool]:
        conn.execute("select 1")
        return {"ok": True}

    web = Path(os.environ.get("WEB_DIR", "web/dist"))
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True))
    return app
