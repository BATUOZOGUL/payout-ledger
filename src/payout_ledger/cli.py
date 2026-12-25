"""payout-ledger migrate | serve | work | demo | lab"""

import argparse
import os
import secrets
import sys
from pathlib import Path

from . import audit, demo, worker
from .db import connect, database_url, migrate
from .problems import Problem


def main() -> None:
    parser = argparse.ArgumentParser(prog="payout-ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the tables")
    commands.add_parser("audit", help="recompute all balances and compare")
    commands.add_parser("work", help="match payments and send events until stopped")
    for name, text in [
        ("serve", "start the API and the screen, with the tokens in LEDGER_TOKENS"),
        ("demo", "fill an empty database with invented data and open it to this computer only"),
    ]:
        command = commands.add_parser(name, help=text)
        command.add_argument("--port", type=int, default=8000)
        if name == "serve":
            command.add_argument("--host", default="127.0.0.1")
    lab = commands.add_parser("lab", help="cause accidents and count the damage")
    lab.add_argument("--rounds", type=int, default=200)
    lab.add_argument("--kills", type=int, default=40)
    lab.add_argument("--output", type=Path)
    options = parser.parse_args()

    if options.command == "lab":
        from .lab import report

        ok = report.run(database_url(), options.rounds, options.kills, options.output)
        sys.exit(not ok)
    if options.command == "work":
        worker.run(webhook_url=os.environ.get("WEBHOOK_URL"))
        return
    if options.command == "audit":
        with connect() as conn:
            checks = audit.run(conn)
        for check in checks:
            print(f"{'ok ' if check.ok else 'BAD'} {check.name}: {check.actual}")
        sys.exit(not all(check.ok for check in checks))

    with connect() as conn:
        applied = migrate(conn)
        if options.command == "migrate":
            print("\n".join(applied) or "Nothing to do.")
            return
        if options.command == "demo":
            try:
                demo.seed(conn)
            except Problem as problem:
                sys.exit(problem.detail)

    import uvicorn

    from .api import create_app

    if options.command == "demo":
        token = secrets.token_urlsafe(24)
        print(f"Open http://127.0.0.1:{options.port}/#token={token}")
        uvicorn.run(
            create_app(tokens={token: "you"}),
            host="127.0.0.1",
            port=options.port,
            log_level="warning",
        )
    else:
        uvicorn.run(create_app(), host=options.host, port=options.port)


if __name__ == "__main__":
    main()
