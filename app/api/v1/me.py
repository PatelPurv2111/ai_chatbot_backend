from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from app.core.auth import bearer_scheme, get_current_user
from app.core.authorization import CurrentUser
from app.core.roles import CLASSIFICATIONS, RESTRICTED, RESTRICTED_READ_ROLES

router = APIRouter(tags=["me"])


class Me(BaseModel):
    subject: str
    username: str | None
    roles: list[str]
    customer_ids: list[str]
    site_ids: list[str]
    # Knowledge classifications this user can read.
    classifications: list[str]
    auth_mode: Literal["oidc", "development"]


@router.get("/me", response_model=Me)
def me(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> Me:
    """Who the caller is and what they can reach; drives the Settings page."""
    restricted = bool(user.roles & RESTRICTED_READ_ROLES)
    return Me(
        subject=user.subject,
        username=user.username,
        roles=sorted(user.roles),
        customer_ids=sorted(user.customer_ids),
        site_ids=sorted(user.site_ids),
        classifications=[c for c in CLASSIFICATIONS if c != RESTRICTED or restricted],
        auth_mode="oidc" if credentials else "development",
    )
