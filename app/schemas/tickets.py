from datetime import datetime
from typing import Literal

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


class SimilarIncident(BaseModel):
    ticket: Ticket
    # Cosine similarity of the two tickets' text, 0-1.
    score: float
    confidence: Literal["high", "medium", "low"]
    # Computed from the tickets, e.g. "Same code: LNK-DOWN-17"; never model-written.
    reasons: list[str]
    # The current user's verdict on this suggestion, if given.
    useful: bool | None = None


class SimilarIncidentList(BaseModel):
    ticket_id: str
    items: list[SimilarIncident]
    # False until the index has been built at least once.
    indexed: bool


class SimilarFeedbackIn(BaseModel):
    useful: bool
