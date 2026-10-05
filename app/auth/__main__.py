"""Create sign-in accounts from the command line.

    python -m app.auth create-user --email md@company.com --name "Jane Doe" \
        --role managing_director --customers customer-alpha --sites alpha-north
    python -m app.auth seed-dev

``create-user`` asks for the password, so it never lands in shell history. Use it
once to create the first managing director, who then manages everyone else from
the Users page.

``seed-dev`` creates an account for every development identity, signing in as
``<name>@alterego-technology.com`` (for example ``rohan@alterego-technology.com``)
with one shared password. It only runs with APP_ENV=development and skips
accounts that already exist; ``--reset`` sets their password instead.
"""

import argparse
import asyncio
import getpass
import sys

from fastapi import HTTPException

from app.core.config import Settings, get_settings
from app.core.development_identities import DEVELOPMENT_USERS, development_email
from app.core.roles import ROLES
from app.repositories.users import SqlUserRepository
from app.services.accounts import AccountFields, AccountService, normalize_email


def _service(settings: Settings) -> AccountService:
    return AccountService(SqlUserRepository(settings.database_url), settings)


def _ask_password() -> str:
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("The passwords do not match.")
    return password


async def create_user(args: argparse.Namespace, settings: Settings) -> int:
    fields = AccountFields(
        email=args.email,
        display_name=args.name,
        role=args.role,
        customer_ids=args.customers,
        site_ids=args.sites,
    )
    try:
        record = await _service(settings).create(fields, _ask_password())
    except HTTPException as exc:
        print(f"Not created: {exc.detail}")
        return 1
    print(f"Created {record.email} ({ROLES[record.role].label}).")
    return 0


async def seed_dev(args: argparse.Namespace, settings: Settings) -> int:
    if not settings.is_development:
        print("seed-dev only runs with APP_ENV=development.")
        return 1
    password = args.password or _ask_password()
    service = _service(settings)
    users = SqlUserRepository(settings.database_url)
    for key, identity in DEVELOPMENT_USERS.items():
        email = development_email(key)
        existing = await users.by_email(normalize_email(email))
        if existing is not None:
            if args.reset:
                await service.reset_password(None, existing.id, password)
                print(f"reset    {email}")
            else:
                print(f"exists   {email}")
            continue
        fields = AccountFields(
            email=email,
            display_name=identity.username or key,
            role=next(iter(identity.roles)),
            customer_ids=sorted(identity.customer_ids),
            site_ids=sorted(identity.site_ids),
        )
        try:
            await service.create(fields, password)
        except HTTPException as exc:
            print(f"Stopped: {exc.detail}")
            return 1
        print(f"created  {email}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.auth")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-user", help="create one account")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True, help="display name")
    create.add_argument("--role", required=True, choices=sorted(ROLES))
    create.add_argument("--customers", nargs="*", default=[], metavar="ID")
    create.add_argument("--sites", nargs="*", default=[], metavar="ID")

    seed = commands.add_parser("seed-dev", help="accounts for development identities")
    seed.add_argument(
        "--password", help="shared password (asked for when omitted)", default=None
    )
    seed.add_argument(
        "--reset", action="store_true", help="also set it on accounts that exist"
    )

    args = parser.parse_args(argv)
    settings = get_settings()
    if args.command == "create-user":
        return asyncio.run(create_user(args, settings))
    return asyncio.run(seed_dev(args, settings))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
