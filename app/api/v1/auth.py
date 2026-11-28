"""Signing in and out, changing your own password, and the role catalog."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.v1.me import describe
from app.core.auth import (
    current_user_of,
    get_current_user,
    issue_token,
    signing_key,
)
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.limits import LoginLimited, ReadLimited
from app.core.roles import (
    OTHER,
    ROLES,
    TICKET_CATEGORIES,
    TicketAccess,
    assignable_roles,
)
from app.schemas.accounts import (
    AccessLevelOut,
    LoginIn,
    PasswordChangeIn,
    RoleCatalog,
    RoleOut,
    SignedIn,
)
from app.services.accounts import AccountService, SignInFailure, get_account_service
from app.services.audit import Auditor, get_auditor

router = APIRouter(prefix="/auth", tags=["auth"])

User = Annotated[CurrentUser, Depends(get_current_user)]
Accounts = Annotated[AccountService, Depends(get_account_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]
Config = Annotated[Settings, Depends(get_settings)]

LEVEL_DESCRIPTIONS: dict[TicketAccess, str] = {
    TicketAccess.NONE: "Cannot see these tickets.",
    TicketAccess.READ: "Can open tickets, comments and changes.",
    TicketAccess.COMMENT: "Can also add work notes.",
    TicketAccess.WORK: "Can also request status and priority changes.",
    TicketAccess.MANAGE: "Can also approve other people's changes.",
}


@router.post("/login", response_model=SignedIn, dependencies=[LoginLimited])
async def login(
    body: LoginIn, accounts: Accounts, audit: Audit, settings: Config
) -> SignedIn:
    """Exchange an email and password for a bearer token."""
    signing_key(settings)  # 503 before touching the account if sign-in is unusable
    try:
        account = await accounts.sign_in(body.email, body.password)
    except SignInFailure as failure:
        await audit.record(
            "auth.login",
            current_user_of(failure.user) if failure.user else None,
            outcome="denied",
            payload={"reason": failure.detail},
        )
        headers = (
            {"WWW-Authenticate": "Bearer"}
            if failure.status_code == status.HTTP_401_UNAUTHORIZED
            else None
        )
        raise HTTPException(
            failure.status_code, failure.detail, headers=headers
        ) from None
    token, expires_at = issue_token(account, settings)
    user = current_user_of(account)
    await audit.record("auth.login", user)
    return SignedIn(access_token=token, expires_at=expires_at, user=describe(user))


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[ReadLimited]
)
async def logout(user: User, accounts: Accounts, audit: Audit) -> Response:
    """Sign out everywhere: every token issued so far stops working."""
    await accounts.sign_out(user)
    await audit.record("auth.logout", user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password", response_model=SignedIn, dependencies=[LoginLimited])
async def change_password(
    body: PasswordChangeIn,
    user: User,
    accounts: Accounts,
    audit: Audit,
    settings: Config,
) -> SignedIn:
    """Change your own password. Other sessions end; this one gets a new token."""
    account = await accounts.change_password(
        user, body.current_password, body.new_password
    )
    await audit.record("auth.password.changed", user)
    token, expires_at = issue_token(account, settings)
    return SignedIn(
        access_token=token,
        expires_at=expires_at,
        user=describe(current_user_of(account)),
    )


_CACHED_ROLE_CATALOG: RoleCatalog | None = None


def _get_role_catalog() -> RoleCatalog:
    global _CACHED_ROLE_CATALOG
    if _CACHED_ROLE_CATALOG is None:
        _CACHED_ROLE_CATALOG = RoleCatalog(
            categories=list(TICKET_CATEGORIES),
            levels=[
                AccessLevelOut(key=level.label, label=level.name.title(), description=text)
                for level, text in LEVEL_DESCRIPTIONS.items()
            ],
            roles=[
                RoleOut(
                    key=role.key,
                    label=role.label,
                    description=role.description,
                    tickets={
                        category: role.access(category).label
                        for category in TICKET_CATEGORIES
                    },
                    other_tickets=role.access(OTHER).label,
                    permissions=sorted(role.permissions),
                    can_create=assignable_roles({role.key}),
                )
                for role in ROLES.values()
            ],
        )
    return _CACHED_ROLE_CATALOG


@router.get("/roles", response_model=RoleCatalog, dependencies=[ReadLimited])
def roles(user: User, response: Response) -> RoleCatalog:
    """Every role and what it may do: the same table the backend enforces."""
    response.headers["Cache-Control"] = "private, max-age=3600"
    return _get_role_catalog()
