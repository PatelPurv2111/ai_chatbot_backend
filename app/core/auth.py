"""Request authentication.

Every protected endpoint depends on ``get_current_user``:

* A bearer token is always validated against the configured OIDC issuer.
* Only when ``APP_ENV=development`` may a request instead name a development
  identity with the ``X-Development-User`` header. Outside development that
  header is ignored and a bearer token is required.
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Any

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.authorization import CurrentUser, require_role
from app.core.config import Settings, get_settings
from app.core.development_identities import DEVELOPMENT_USERS

bearer_scheme = HTTPBearer(auto_error=False)

ALLOWED_ALGORITHMS = ["RS256", "ES256"]
DISCOVERY_TIMEOUT_SECONDS = 5


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _as_strings(value: Any) -> frozenset[str]:
    if isinstance(value, str):
        return frozenset({value})
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return frozenset(value)
    return frozenset()


def _roles(claims: dict[str, Any]) -> frozenset[str]:
    roles = _as_strings(claims.get("roles")) | _as_strings(claims.get("groups"))
    realm_access = claims.get("realm_access")
    if isinstance(realm_access, dict):
        roles |= _as_strings(realm_access.get("roles"))
    return roles


def _user_from_claims(claims: dict[str, Any]) -> CurrentUser:
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise _unauthorized("Token subject is missing")
    username = claims.get("preferred_username")
    return CurrentUser(
        subject=subject,
        username=username if isinstance(username, str) else None,
        roles=_roles(claims),
        customer_ids=_as_strings(claims.get("customer_ids")),
        site_ids=_as_strings(claims.get("site_ids")),
    )


@lru_cache
def get_jwks_client(issuer: str, jwks_url: str | None) -> PyJWKClient:
    """Return a cached JWKS client so signing keys are not refetched per request."""
    if jwks_url is None:
        discovery_url = issuer.rstrip("/") + "/.well-known/openid-configuration"
        response = httpx.get(discovery_url, timeout=DISCOVERY_TIMEOUT_SECONDS)
        response.raise_for_status()
        jwks_url = response.json()["jwks_uri"]
    return PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)


def _user_from_bearer_token(token: str, settings: Settings) -> CurrentUser:
    if not settings.oidc_issuer or not settings.oidc_audience:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC is not configured"
        )
    try:
        jwks = get_jwks_client(settings.oidc_issuer, settings.oidc_jwks_url)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Identity provider unavailable"
        ) from exc
    try:
        key = jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key,
            algorithms=ALLOWED_ALGORITHMS,
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Identity provider unavailable"
        ) from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Invalid bearer token") from exc
    return _user_from_claims(claims)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_development_user: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> CurrentUser:
    if credentials is not None:
        return _user_from_bearer_token(credentials.credentials, settings)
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
