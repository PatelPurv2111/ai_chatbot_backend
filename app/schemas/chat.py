import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ToolStatus = Literal["ok", "not_found", "invalid", "denied", "timeout", "error"]


class ToolCallRecord(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]
    status: ToolStatus
    summary: str
    duration_ms: int
    # Tickets the call returned, so the UI can link them.
    ticket_ids: list[str] = Field(default_factory=list)
    # Set when the call drafted a ticket change, so the UI can show it for review.
    change_id: str | None = None


class ChatCitation(BaseModel):
    # The number the answer uses, as in "[2]".
    source: int
    document_id: uuid.UUID
    title: str
    version: int
    page: int
    section: str | None
    # Used internally to generate answers; excluded from API serialization.
    snippet: str = Field(default="", exclude=True)
    classification: str
    # False when the answer did not reference it but it was retrieved.
    cited: bool


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value else None


class FeedbackOut(BaseModel):
    rating: Literal["up", "down"]
    note: str | None


class ChatMessageOut(BaseModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    tool_calls: list[ToolCallRecord]
    citations: list[ChatCitation]
    model: str | None
    # Assistant answers: prompt version, settings and timings, for tracing.
    meta: dict[str, Any] = Field(default_factory=dict)
    # The current user's own rating of this answer, if any.
    feedback: FeedbackOut | None = None
    created_at: datetime


class ChatSessionOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ChatSessionList(BaseModel):
    items: list[ChatSessionOut]


class ChatSessionDetail(ChatSessionOut):
    messages: list[ChatMessageOut]


class SendMessageRequest(BaseModel):
    # Omit to start a new conversation.
    session_id: uuid.UUID | None = None
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message is empty")
        return value


class SendMessageResponse(BaseModel):
    session: ChatSessionOut
    user_message: ChatMessageOut
    assistant_message: ChatMessageOut


class ChatToolOut(BaseModel):
    name: str
    label: str
    description: str


class ChatToolList(BaseModel):
    model: str
    # True when the model runs on the organisation's own server (Ollama).
    local: bool
    prompt_version: str
    items: list[ChatToolOut]
