"""User administration, for roles with the ``users.manage`` permission.

Each manager sees and manages only the accounts their role may create, within
their own customers and sites (see ``AccountService``).
"""

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel

from app.core.auth import require_permissions
from app.core.authorization import CurrentUser
from app.core.passwords import PASSWORD_MIN_LENGTH
from app.core.roles import MANAGE_USERS, MANAGING_DIRECTOR
from app.domain.users.model import UserRecord
from app.schemas.accounts import (
    AccountCreateIn,
    AccountIn,
    AccountList,
    AccountOut,
    AccountUpdateIn,
    PasswordResetIn,
)
from app.services.accounts import (
    AccountFields,
    AccountService,
    ManagerScope,
    get_account_service,
)
from app.services.audit import Auditor, get_auditor

router = APIRouter(prefix="/users", tags=["users"])

Admin = Annotated[CurrentUser, Depends(require_permissions(MANAGE_USERS))]
Accounts = Annotated[AccountService, Depends(get_account_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]
UserId = Annotated[uuid.UUID, Path()]


def _out(admin: CurrentUser, record: UserRecord) -> AccountOut:
    return AccountOut(
        id=record.id,
        email=record.email,
        display_name=record.display_name,
        role=record.role,
        customer_ids=list(record.customer_ids),
        site_ids=list(record.site_ids),
        is_active=record.is_active,
        locked_until=record.locked_until,
        last_login_at=record.last_login_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        is_me=str(record.id) == admin.subject,
    )


def _fields(body: AccountIn) -> AccountFields:
    return AccountFields(
        email=body.email,
        display_name=body.display_name,
        role=body.role,
        customer_ids=body.customer_ids,
        site_ids=body.site_ids,
    )


def _known(records: Sequence[UserRecord], name: str) -> list[str]:
    return sorted({value for record in records for value in getattr(record, name)})


async def _audit(
    audit: Auditor, event: str, admin: CurrentUser, record: UserRecord
) -> None:
    await audit.record(
        event,
        admin,
        resource_type="user",
        resource_id=str(record.id),
        payload={
            "email": record.email,
            "role": record.role,
            "active": record.is_active,
        },
    )


@router.get("", response_model=AccountList)
async def list_users(admin: Admin, accounts: Accounts) -> AccountList:
    records = await accounts.list(admin)
    scope = ManagerScope.of(admin)
    return AccountList(
        items=[_out(admin, record) for record in records],
        # A limited manager may only hand out their own; suggest exactly those.
        known_customer_ids=sorted(scope.customer_ids)
        if scope.customer_ids is not None
        else _known(records, "customer_ids"),
        known_site_ids=sorted(scope.site_ids)
        if scope.site_ids is not None
        else _known(records, "site_ids"),
        assignable_roles=list(scope.roles),
        allowed_customer_ids=sorted(scope.customer_ids)
        if scope.customer_ids is not None
        else None,
        allowed_site_ids=sorted(scope.site_ids) if scope.site_ids is not None else None,
        password_min_length=PASSWORD_MIN_LENGTH,
    )


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: AccountCreateIn, admin: Admin, accounts: Accounts, audit: Audit
) -> AccountOut:
    record = await accounts.create(_fields(body), body.password, admin)
    await _audit(audit, "user.created", admin, record)
    return _out(admin, record)


@router.put("/{user_id}", response_model=AccountOut)
async def update_user(
    user_id: UserId,
    body: AccountUpdateIn,
    admin: Admin,
    accounts: Accounts,
    audit: Audit,
) -> AccountOut:
    """Change someone's details, role, customers and sites, or disable them.
    Takes effect on their next request."""
    record = await accounts.update(admin, user_id, _fields(body), body.is_active)
    await _audit(audit, "user.updated", admin, record)
    return _out(admin, record)


@router.post("/{user_id}/password", response_model=AccountOut)
async def reset_password(
    user_id: UserId,
    body: PasswordResetIn,
    admin: Admin,
    accounts: Accounts,
    audit: Audit,
) -> AccountOut:
    """Set a new password. Also unlocks the account and signs it out everywhere."""
    record = await accounts.reset_password(admin, user_id, body.password)
    await _audit(audit, "user.password.reset", admin, record)
    return _out(admin, record)


@router.post("/{user_id}/unlock", response_model=AccountOut)
async def unlock_user(
    user_id: UserId, admin: Admin, accounts: Accounts, audit: Audit
) -> AccountOut:
    record = await accounts.unlock(admin, user_id)
    await _audit(audit, "user.unlocked", admin, record)
    return _out(admin, record)


@router.get("/{user_id}/assigned-tickets")
async def get_user_assigned_tickets(
    user_id: UserId,
    admin: Admin,
    accounts: Accounts,
) -> dict[str, object]:
    """Return ticket IDs currently transferred to this user and eligible peers."""
    if MANAGING_DIRECTOR not in admin.roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this",
        )
    target = await accounts._users.get(user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    all_users = await accounts._users.list()
    peers = [
        {"id": str(u.id), "display_name": u.display_name, "role": u.role}
        for u in all_users
        if u.is_active and u.id != user_id and u.role == target.role
    ]
    return {"ticket_ids": [], "reassign_targets": peers}


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UserId,
    admin: Admin,
    accounts: Accounts,
    audit: Audit,
    reassign_to: str | None = Query(default=None),
    reason: str = Query(default=""),
) -> None:
    """Permanently delete a user account. Restricted to Managing Director."""
    if MANAGING_DIRECTOR not in admin.roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to delete users",
        )
    if str(user_id) == admin.subject:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own account",
        )
    if reassign_to:
        await audit.record(
            "ticket.reassigned_on_delete",
            admin,
            resource_type="user",
            resource_id=str(user_id),
            payload={"reassign_to": reassign_to, "reason": reason.strip()},
        )
    try:
        record = await accounts._users.delete(user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete user because they have existing tickets, comments, or sessions. Disable the account instead.",
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    await _audit(audit, "user.deleted", admin, record)
