"""Typed identity and tenant-access policy helpers."""

from dataclasses import dataclass

from fastapi import HTTPException, status


@dataclass(frozen=True, slots=True)
class CurrentUser:
    subject: str
    username: str | None
    roles: frozenset[str]
    customer_ids: frozenset[str]
    site_ids: frozenset[str]


def require_role(user: CurrentUser, *allowed_roles: str) -> None:
    if not user.roles.intersection(allowed_roles):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")


def require_resource_access(
    user: CurrentUser, customer_id: str, site_id: str | None = None
) -> None:
    if customer_id not in user.customer_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Customer access denied")
    if site_id is not None and site_id not in user.site_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Site access denied")
