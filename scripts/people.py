"""People and credits from the command line (ADR-011, MVP before the admin page, T-116).

Writes the same ledger rows through the same code as the API, so balances and idempotency cannot be bypassed by a
hand-written SQL mistake. Reads the database from the environment exactly like the backend (DATABASE_URL, or
DATABASE_URL_UNPOOLED); nothing about the connection is written here. A person appears once they have signed in.

    uv run --project backend python scripts/people.py list
    uv run --project backend python scripts/people.py load <login or gh:id> 25 --note "December top-up"
    uv run --project backend python scripts/people.py adjust <login or gh:id> -5 --note "double load by mistake"
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from research_team.config import Settings
from research_team.credits import MICRO_PER_CREDIT, CreditPolicy, CreditService, credits
from research_team.persistence.repository import RunRepository, create_engine

MAX_LOAD_CREDITS = 2_000  # a typo guard: 20 USD in one entry


async def main(args: argparse.Namespace) -> int:
    settings = Settings()
    engine = create_engine(settings.database_url)
    repo = RunRepository(engine)
    service = CreditService(repo, CreditPolicy(settings.welcome_credits, settings.user_min_run_credits,
                                               settings.user_max_run_credits))
    try:
        if args.command == "list":
            for person in await repo.list_users():
                account = await service.account(person.id)
                print(f"{person.id:<16} {person.login or '-':<20} balance {credits(account.balance_micro):>8} "
                      f"reserved {credits(account.reserved_micro):>6}")
            return 0
        user = await repo.find_user(args.who)
        if user is None:
            print(f"No one called {args.who!r} has signed in yet.")
            return 1
        await service.account(user.id)  # grants the welcome credits first, if they never had them
        amount = round(args.credits * MICRO_PER_CREDIT)
        if args.command == "load":
            if not 0 < args.credits <= MAX_LOAD_CREDITS:
                print(f"Load between 1 and {MAX_LOAD_CREDITS} credits.")
                return 1
            kind = "admin_load"
        else:
            balance = await repo.credit_balance(user.id)
            if not args.note or balance + amount < 0:
                print("An adjustment needs --note and cannot take the balance below zero.")
                return 1
            kind = "admin_adjust"
        key = args.key or f"{kind}:{uuid.uuid4()}"
        if not await repo.add_credit(user.id, kind, amount, key, actor="scripts/people.py", note=args.note):
            print(f"Already written (key {key}); nothing changed.")
        print(f"{user.login or user.id}: balance {credits(await repo.credit_balance(user.id))} credits")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="everyone who has signed in, with their credits")
    for name, help_text in (("load", "add credits"), ("adjust", "correct a mistake (may be negative)")):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("who", help="GitHub login or gh:<numeric id>")
        sub.add_argument("credits", type=float)
        sub.add_argument("--note", help="your reason (never shown to the person)")
        sub.add_argument("--key", help="idempotency key: the same key writes once")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
