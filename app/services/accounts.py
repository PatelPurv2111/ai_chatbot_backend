"""Sign-in and user accounts.

Sign-in answers "wrong email or password" the same way for a missing account
and a wrong password, and spends the same time on both. After
``auth_max_failed_logins`` wrong passwords in a row the account is locked for
``auth_lockout_minutes``; a correct password does not unlock it early.

Accounts are created by people with the ``users.manage`` permission, never by
the person themselves. A manager may only create and manage accounts of the
roles listed as ``assignable`` for their own role, and only within their own
customers and sites, so nobody can hand out more than they have. The
``users.manage_all`` permission (the managing director) lifts both limits.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import Depends, HTTPException, status

from app.core.auth import get_user_repository
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.passwords import (
    burn_verification,
    hash_password,
    needs_rehash,
    password_problem,
    verify_password,
)
from app.core.roles import (
    MANAGE_ALL_USERS,
    MANAGE_USERS,
    ROLES,
    assignable_roles,
    has_permission,
)
from app.domain.users.model import UserRecord
from app.repositories.users import EmailTaken, UserRepository

logger = structlog.get_logger()

WRONG_CREDENTIALS = "Incorrect email or password"
USER_NOT_FOUND = "User not found"


def normalize_email(email: str) -> str:
    return email.strip().casefold()


class SignInFailure(Exception):
    """Sign-in was refused. ``user`` is set when the account exists."""

    def __init__(self, status_code: int, detail: str, user: UserRecord | None) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.user = user


@dataclass(frozen=True, slots=True)
class AccountFields:
    email: str
    display_name: str
    role: str
    customer_ids: Sequence[str]
    site_ids: Sequence[str]


@dataclass(frozen=True, slots=True)
class ManagerScope:
    """What one manager may hand out. ``None`` customers/sites: no limit."""

    roles: tuple[str, ...]
    customer_ids: frozenset[str] | None
    site_ids: frozenset[str] | None

    @classmethod
    def of(cls, manager: CurrentUser) -> "ManagerScope":
        if has_permission(manager.roles, MANAGE_ALL_USERS):
            return cls(tuple(assignable_roles(manager.roles)), None, None)
        return cls(
            tuple(assignable_roles(manager.roles)),
            manager.customer_ids,
            manager.site_ids,
        )

    def within(self, customer_ids: Sequence[str], site_ids: Sequence[str]) -> bool:
        if self.customer_ids is None or self.site_ids is None:
            return True
        return set(customer_ids) <= self.customer_ids and set(site_ids) <= self.site_ids

    def covers(self, record: UserRecord) -> bool:
        """May this manager see and manage ``record``?"""
        return record.role in self.roles and self.within(
            record.customer_ids, record.site_ids
        )


class AccountService:
    def __init__(self, users: UserRepository, settings: Settings) -> None:
        self._users = users
        self._settings = settings

    # --- Signing in ----------------------------------------------------------------

    async def sign_in(self, email: str, password: str) -> UserRecord:
        """The account for these credentials, or ``SignInFailure``."""
        user = await self._users.by_email(normalize_email(email))
        if user is None:
            burn_verification(password)
            raise SignInFailure(status.HTTP_401_UNAUTHORIZED, WRONG_CREDENTIALS, None)
        now = datetime.now(UTC)
        if user.locked_until is not None and user.locked_until > now:
            burn_verification(password)
            minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
            raise SignInFailure(
                status.HTTP_423_LOCKED,
                "This account is locked after too many failed sign-ins. "
                f"Try again in {minutes} min or ask an administrator.",
                user,
            )
        if not verify_password(user.password_hash, password):
            await self._record_failure(user, now)
            raise SignInFailure(status.HTTP_401_UNAUTHORIZED, WRONG_CREDENTIALS, user)
        if not user.is_active:
            raise SignInFailure(
                status.HTTP_403_FORBIDDEN,
                "This account is disabled. Ask an administrator.",
                user,
            )
        fields: dict[str, object] = {
            "failed_logins": 0,
            "locked_until": None,
            "last_login_at": now,
        }
        if needs_rehash(user.password_hash):
            fields["password_hash"] = hash_password(password)
        updated = await self._users.update(user.id, **fields)
        return updated or user

    async def _record_failure(self, user: UserRecord, now: datetime) -> None:
        failures = user.failed_logins + 1
        if failures >= self._settings.auth_max_failed_logins:
            lock = now + timedelta(minutes=self._settings.auth_lockout_minutes)
            await self._users.update(user.id, failed_logins=0, locked_until=lock)
            logger.warning("account_locked", user_id=str(user.id))
        else:
            await self._users.update(user.id, failed_logins=failures)

    async def sign_out(self, user: CurrentUser) -> None:
        """Ends every session of this user, on every device."""
        record = await self._account_of(user)
        await self._users.update(record.id, token_version=record.token_version + 1)

    async def change_password(
        self, user: CurrentUser, current: str, new: str
    ) -> UserRecord:
        record = await self._account_of(user)
        if not verify_password(record.password_hash, current):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Your current password is not correct",
            )
        self._check_password(new, record.email)
        updated = await self._users.update(
            record.id,
            password_hash=hash_password(new),
            token_version=record.token_version + 1,
        )
        return updated or record

    # --- Administration ------------------------------------------------------------

    async def list(self, manager: CurrentUser) -> Sequence[UserRecord]:
        """The accounts this manager may manage."""
        scope = ManagerScope.of(manager)
        return [record for record in await self._users.list() if scope.covers(record)]

    async def create(
        self,
        fields: AccountFields,
        password: str,
        manager: CurrentUser | None = None,
    ) -> UserRecord:
        """``manager`` is ``None`` only for the command line, which has no limits."""
        email = normalize_email(fields.email)
        self._check_role(fields.role)
        if manager is not None:
            self._check_grant(ManagerScope.of(manager), fields)
        self._check_password(password, email)
        now = datetime.now(UTC)
        record = UserRecord(
            id=uuid.uuid4(),
            email=email,
            display_name=fields.display_name.strip(),
            role=fields.role,
            customer_ids=_clean(fields.customer_ids),
            site_ids=_clean(fields.site_ids),
            password_hash=hash_password(password),
            is_active=True,
            token_version=0,
            failed_logins=0,
            locked_until=None,
            last_login_at=None,
            created_at=now,
            updated_at=now,
        )
        try:
            return await self._users.create(record)
        except EmailTaken:
            raise _email_taken() from None

    async def update(
        self,
        manager: CurrentUser,
        user_id: uuid.UUID,
        fields: AccountFields,
        is_active: bool,
    ) -> UserRecord:
        record = await self._managed(manager, user_id)
        self._check_role(fields.role)
        self._check_grant(ManagerScope.of(manager), fields)
        if str(record.id) == manager.subject:
            # Guard against locking yourself, and possibly everyone, out.
            if not is_active:
                raise _conflict("You cannot disable your own account")
            if not has_permission({fields.role}, MANAGE_USERS):
                raise _conflict("You cannot remove your own administrator role")
        try:
            updated = await self._users.update(
                record.id,
                email=normalize_email(fields.email),
                display_name=fields.display_name.strip(),
                role=fields.role,
                customer_ids=_clean(fields.customer_ids),
                site_ids=_clean(fields.site_ids),
                is_active=is_active,
            )
        except EmailTaken:
            raise _email_taken() from None
        return updated or record

    async def reset_password(
        self, manager: CurrentUser | None, user_id: uuid.UUID, password: str
    ) -> UserRecord:
        """Sets a new password, unlocks the account and ends its sessions.
        ``manager`` is ``None`` only for the command line."""
        record = (
            await self._get(user_id)
            if manager is None
            else await self._managed(manager, user_id)
        )
        self._check_password(password, record.email)
        updated = await self._users.update(
            record.id,
            password_hash=hash_password(password),
            token_version=record.token_version + 1,
            failed_logins=0,
            locked_until=None,
        )
        return updated or record

    async def unlock(self, manager: CurrentUser, user_id: uuid.UUID) -> UserRecord:
        record = await self._managed(manager, user_id)
        updated = await self._users.update(
            record.id, failed_logins=0, locked_until=None
        )
        return updated or record

    # --- Helpers -------------------------------------------------------------------

    async def _get(self, user_id: uuid.UUID) -> UserRecord:
        record = await self._users.get(user_id)
        if record is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, USER_NOT_FOUND)
        return record

    async def _managed(self, manager: CurrentUser, user_id: uuid.UUID) -> UserRecord:
        """The account, if this manager may manage it. Accounts outside their
        reach are "not found", the same as everywhere else."""
        record = await self._get(user_id)
        if not ManagerScope.of(manager).covers(record):
            raise HTTPException(status.HTTP_404_NOT_FOUND, USER_NOT_FOUND)
        return record

    def _check_grant(self, scope: ManagerScope, fields: AccountFields) -> None:
        if fields.role not in scope.roles:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your role cannot create {ROLES[fields.role].label} accounts",
            )
        if not scope.within(fields.customer_ids, fields.site_ids):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "You can only give access to your own customers and sites",
            )

    async def _account_of(self, user: CurrentUser) -> UserRecord:
        """The account behind a signed-in user; development identities have none."""
        try:
            user_id = uuid.UUID(user.subject)
        except ValueError:
            user_id = None
        record = await self._users.get(user_id) if user_id else None
        if record is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This identity has no account. Sign in with an email and password.",
            )
        return record

    def _check_role(self, role: str) -> None:
        if role not in ROLES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown role: {role}"
            )

    def _check_password(self, password: str, email: str) -> None:
        problem = password_problem(password, email)
        if problem is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)


def _clean(values: Sequence[str]) -> tuple[str, ...]:
    """Trimmed, de-duplicated, in the order given."""
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


def _email_taken() -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT, "Another account already uses this email"
    )


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def get_account_service(
    users: UserRepository = Depends(get_user_repository),
    settings: Settings = Depends(get_settings),
) -> AccountService:
    return AccountService(users, settings)
