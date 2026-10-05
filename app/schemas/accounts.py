import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.passwords import PASSWORD_MAX_LENGTH

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+$"
ScopeId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=255,
        pattern=r"^[A-Za-z0-9_.-]+$",
    ),
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginIn(BaseModel):
    # Passwords are not stripped: a password is exactly what was typed.
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class PasswordChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class Me(BaseModel):
    subject: str
    username: str | None
    email: str | None
    roles: list[str]
    customer_ids: list[str]
    site_ids: list[str]
    # Knowledge classifications this user can read.
    classifications: list[str]
    # Ticket category -> none, read, comment, work or manage.
    ticket_access: dict[str, str]
    # Account-wide permissions, e.g. "users.manage".
    permissions: list[str]
    auth_mode: Literal["password", "development"]


class SignedIn(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: Me


class RoleOut(BaseModel):
    key: str
    label: str
    description: str
    # Ticket category -> access level.
    tickets: dict[str, str]
    # Access to tickets of any other category.
    other_tickets: str
    permissions: list[str]
    # Roles it may create accounts for.
    can_create: list[str]


class AccessLevelOut(BaseModel):
    key: str
    label: str
    description: str


class RoleCatalog(BaseModel):
    categories: list[str]
    levels: list[AccessLevelOut]
    roles: list[RoleOut]


class AccountIn(Strict):
    email: str = Field(min_length=3, max_length=255, pattern=EMAIL_PATTERN)
    display_name: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=64)
    customer_ids: list[ScopeId] = Field(default_factory=list, max_length=100)
    site_ids: list[ScopeId] = Field(default_factory=list, max_length=500)


# Passwords are kept exactly as typed, never stripped.
Password = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False, min_length=1, max_length=PASSWORD_MAX_LENGTH
    ),
]


class AccountCreateIn(AccountIn):
    password: Password


class AccountUpdateIn(AccountIn):
    is_active: bool


class PasswordResetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class AccountOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    customer_ids: list[str]
    site_ids: list[str]
    is_active: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime
    is_me: bool


class AccountList(BaseModel):
    # Only the accounts this manager may manage.
    items: list[AccountOut]
    # Customers and sites to suggest in the form.
    known_customer_ids: list[str]
    known_site_ids: list[str]
    # Roles this manager may give out, in rule-book order.
    assignable_roles: list[str]
    # The customers and sites they may give out; ``None`` means any.
    allowed_customer_ids: list[str] | None
    allowed_site_ids: list[str] | None
    password_min_length: int
