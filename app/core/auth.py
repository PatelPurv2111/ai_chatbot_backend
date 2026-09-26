"""OIDC bearer-token authentication. No token is trusted without issuer config."""

from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings

bearer_scheme = HTTPBearer(auto_error=False)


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
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token subject is missing")
    username = claims.get("preferred_username")
    return CurrentUser(
        subject=subject,
        username=username if isinstance(username, str) else None,
        roles=_roles(claims),
        customer_ids=_as_strings(claims.get("customer_ids")),
        site_ids=_as_strings(claims.get("site_ids")),
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> CurrentUser:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bearer token required")
    if not settings.oidc_issuer or not settings.oidc_audience:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC is not configured"
        )
    try:
        jwks = PyJWKClient(settings.oidc_issuer.rstrip("/") + "/.well-known/jwks.json")
        key = jwks.get_signing_key_from_jwt(credentials.credentials).key
        claims = jwt.decode(
            credentials.credentials,
            key,
            algorithms=["RS256", "ES256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid bearer token"
        ) from exc
    return _user_from_claims(claims)
