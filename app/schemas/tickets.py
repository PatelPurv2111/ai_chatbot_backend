from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Ticket(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    subject: str
    status: str
    priority: str
    customer_id: str
    site_id: str
    category: str
    updated_at: datetime
    requester: str
    summary: str


class TicketComment(BaseModel):
    model_config = ConfigDict(frozen=True)

    author: str
    body: str
    created_at: datetime


class TicketFilters(BaseModel):
    model_config = ConfigDict(frozen=True)

    query: str | None = None
    status: str | None = None
    priority: str | None = None


class TicketPage(BaseModel):
    items: list[Ticket]
    total: int
    page: int
    page_size: int
    # Counts across every accessible match, not just this page.
    status_counts: dict[str, int]


class TicketCommentList(BaseModel):
    items: list[TicketComment]
