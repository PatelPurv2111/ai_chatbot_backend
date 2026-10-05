"""Development sign-in support. Every route here is 404 outside development."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.development_identities import DEVELOPMENT_USERS, development_email

router = APIRouter(prefix="/auth", tags=["auth"])


class DevelopmentIdentity(BaseModel):
    # Value to send as the X-Development-User header.
    key: str
    # Sign-in email of the seeded account (``python -m app.auth seed-dev``).
    email: str
    username: str | None
    roles: list[str]
    customer_ids: list[str]
    site_ids: list[str]


class DevelopmentIdentityList(BaseModel):
    items: list[DevelopmentIdentity]


@router.get("/development-identities", response_model=DevelopmentIdentityList)
def development_identities(
    settings: Annotated[Settings, Depends(get_settings)],
) -> DevelopmentIdentityList:
    """Fixture identities for the development login page. Unauthenticated on
    purpose: it only exists when APP_ENV=development, like the header itself."""
    if not settings.is_development:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    return DevelopmentIdentityList(
        items=[
            DevelopmentIdentity(
                key=key,
                email=development_email(key),
                username=user.username,
                roles=sorted(user.roles),
                customer_ids=sorted(user.customer_ids),
                site_ids=sorted(user.site_ids),
            )
            for key, user in DEVELOPMENT_USERS.items()
        ]
    )
