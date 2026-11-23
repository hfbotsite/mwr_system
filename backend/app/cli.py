"""Management CLI: ``python -m app.cli <command>``.

Commands:
    create-owner --email ... --password ...   Bootstrap the first owner.
"""

import argparse
import asyncio
import sys

from app.core.db import get_session_factory
from app.services.identity import create_owner


async def _create_owner(email: str, password: str) -> int:
    factory = get_session_factory()
    async with factory() as session:
        try:
            user = await create_owner(session, email, password)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
    print(f"Owner created: id={user.id} email={user.email}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.cli", description="TGI management CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    owner_parser = subparsers.add_parser(
        "create-owner", help="Create the owner user (email + password login)"
    )
    owner_parser.add_argument("--email", required=True)
    owner_parser.add_argument("--password", required=True)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "create-owner":
        exit_code = asyncio.run(_create_owner(args.email, args.password))
        if exit_code != 0:
            raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
