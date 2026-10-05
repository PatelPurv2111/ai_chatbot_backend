"""A stored user account."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    customer_ids: tuple[str, ...]
    site_ids: tuple[str, ...]
    password_hash: str
    is_active: bool
    token_version: int
    failed_logins: int
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime
