"""Request authentication.

Every protected endpoint depends on ``get_current_user``:

* A bearer token is one this service issued at sign-in (``POST /auth/login``). It
  is checked against the account on every request, so a disabled account, a
  changed role or a reset password takes effect at once.
* Only when ``APP_ENV=development`` may a request instead name a development
  identity with the ``X-Development-User`` header (tests and local scripts).
  Outside development that header is ignored and a bearer token is required.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.authorization import CurrentUser, require_permission, require_role
from app.core.config import Settings, get_settings
from app.core.development_identities import DEVELOPMENT_USERS
from app.domain.users.model import UserRecord
from app.repositories.users import SqlUserRepository, UserRepository

bearer_scheme = HTTPBearer(auto_error=False)

TOKEN_ALGORITHM = "HS256"
TOKEN_ISSUER = "ai-service-assistant"
NOT_CONFIGURED = "Sign-in is not configured"


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_user_repository(settings: Settings = Depends(get_settings)) -> UserRepository:
    return SqlUserRepository(settings.database_url)


def signing_key(settings: Settings) -> str:
    key = settings.token_signing_key
    if key is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_CONFIGURED)
    return key


def issue_token(user: UserRecord, settings: Settings) -> tuple[str, datetime]:
    """A signed token for ``user`` and when it expires."""
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=settings.auth_token_minutes)
    claims: dict[str, Any] = {
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_ISSUER,
        "sub": str(user.id),
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        # Raised on sign-out and password changes, which ends older tokens.
        "ver": user.token_version,
    }
    return jwt.encode(claims, signing_key(settings), TOKEN_ALGORITHM), expires


def current_user_of(user: UserRecord) -> CurrentUser:
    return CurrentUser(
        subject=str(user.id),
        username=user.display_name,
        roles=frozenset({user.role}),
        customer_ids=frozenset(user.customer_ids),
        site_ids=frozenset(user.site_ids),
        email=user.email,
    )


async def _user_from_bearer_token(
    token: str, settings: Settings, users: UserRepository
) -> CurrentUser:
    try:
        claims = jwt.decode(
            token,
            signing_key(settings),
            algorithms=[TOKEN_ALGORITHM],
            audience=TOKEN_ISSUER,
            issuer=TOKEN_ISSUER,
            options={"require": ["exp", "iat", "sub", "ver"]},
        )
        user_id = uuid.UUID(str(claims["sub"]))
    except (jwt.PyJWTError, ValueError) as exc:
        raise _unauthorized("Invalid bearer token") from exc
    user = await users.get(user_id)
    if user is None or not user.is_active or claims["ver"] != user.token_version:
        raise _unauthorized("Your session has ended. Sign in again.")
    return current_user_of(user)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_development_user: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    users: UserRepository = Depends(get_user_repository),
) -> CurrentUser:
    if credentials is not None:
        return await _user_from_bearer_token(credentials.credentials, settings, users)
    if settings.is_development and x_development_user is not None:
        user = DEVELOPMENT_USERS.get(x_development_user.casefold())
        if user is None:
            raise _unauthorized("Unknown development user")
        return user
    raise _unauthorized("Bearer token required")


def require_roles(*allowed_roles: str) -> Callable[..., CurrentUser]:
    """Dependency factory: authenticate, then require one of ``allowed_roles``."""

    def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        require_role(user, *allowed_roles)
        return user

    return dependency


def require_permissions(permission: str) -> Callable[..., CurrentUser]:
    """Dependency factory: authenticate, then require an account-wide permission."""

    def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        require_permission(user, permission)
        return user

    return dependency
