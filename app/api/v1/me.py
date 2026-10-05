from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.auth import get_current_user
from app.core.authorization import CurrentUser
from app.core.roles import (
    CLASSIFICATIONS,
    RESTRICTED,
    RESTRICTED_READ_ROLES,
    TICKET_CATEGORIES,
    permissions_of,
    ticket_access,
)
from app.schemas.accounts import Me

router = APIRouter(tags=["me"])


def describe(user: CurrentUser) -> Me:
    restricted = bool(user.roles & RESTRICTED_READ_ROLES)
    return Me(
        subject=user.subject,
        username=user.username,
        email=user.email,
        roles=sorted(user.roles),
        customer_ids=sorted(user.customer_ids),
        site_ids=sorted(user.site_ids),
        classifications=[c for c in CLASSIFICATIONS if c != RESTRICTED or restricted],
        ticket_access={
            category: ticket_access(user.roles, category).label
            for category in TICKET_CATEGORIES
        },
        permissions=permissions_of(user.roles),
        # Only accounts have an email; development identities do not.
        auth_mode="password" if user.email else "development",
    )


@router.get("/me", response_model=Me)
def me(user: Annotated[CurrentUser, Depends(get_current_user)]) -> Me:
    """Who the caller is and what they can reach; drives the Settings page."""
    return describe(user)
