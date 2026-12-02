"""Create the first organization administrator (or another organization with its admin).

There is no public sign-up: the first person is created here, everyone else is invited from
the web app. The password is read from ``ITW_ADMIN_PASSWORD`` when set (for automation) and
otherwise prompted for without echo; it is never printed or logged.

    python -m app.scripts.create_admin --email ops@example.com --name "Ops Lead"
    python -m app.scripts.create_admin --email a@acme.test --name A --org acme --org-name "Acme"

Without ``--org`` the user joins the platform organization (the one that owns the
simulator fleet). Refuses to touch an email that already exists.
"""

import argparse
import asyncio
import getpass
import logging
import os
import re
import sys

from sqlalchemy import func, select

from app.auth.service import platform_organization
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.security import hash_password, password_problem
from app.db.session import dispose_engine, get_sessionmaker
from app.models import Organization, User
from app.models.operations import UserRole
from app.operations.audit import audit

logger = logging.getLogger("create_admin")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def _password() -> str:
    value = os.environ.get("ITW_ADMIN_PASSWORD")
    if value is None:
        value = getpass.getpass("Password (min 12 characters): ")
        if getpass.getpass("Repeat password: ") != value:
            raise SystemExit("Passwords do not match")
    if problem := password_problem(value):
        raise SystemExit(problem)
    return value


async def create_admin(email: str, name: str, org_slug: str | None, org_name: str | None) -> str:
    email = email.strip().lower()
    async with get_sessionmaker()() as session:
        if await session.scalar(select(User.id).where(func.lower(User.email) == email)):
            raise SystemExit(f"A user with email {email} already exists; nothing changed")
        if org_slug is None:
            org = await platform_organization(session)
        else:
            if not SLUG.match(org_slug):
                raise SystemExit("--org must be lowercase letters, digits and dashes")
            found = await session.scalar(select(Organization).where(Organization.slug == org_slug))
            if found is None:
                found = Organization(slug=org_slug, name=org_name or org_slug)
                session.add(found)
                await session.flush()
            org = found
        user = User(
            organization_id=org.id,
            email=email,
            name=name,
            role=UserRole.ORG_ADMIN,
            password_hash=hash_password(_password()),
        )
        session.add(user)
        await session.flush()
        audit(
            session,
            action="user.created_by_cli",
            entity_type="user",
            entity_id=user.id,
            actor_id=None,
            organization_id=org.id,
            role=UserRole.ORG_ADMIN.value,
        )
        await session.commit()
        return org.slug


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--org", help="organization slug (default: the platform organization)")
    parser.add_argument("--org-name", help="display name when --org creates a new organization")
    args = parser.parse_args()
    configure_logging(get_settings().log_level)

    async def run() -> str:
        try:
            return await create_admin(args.email, args.name, args.org, args.org_name)
        finally:
            await dispose_engine()

    slug = asyncio.run(run())
    print(f"Created organization admin {args.email.strip().lower()} in '{slug}'", file=sys.stderr)


if __name__ == "__main__":
    main()
