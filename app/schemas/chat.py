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


class ChatCitation(BaseModel):
    # The number the answer uses, as in "[2]".
    source: int
    document_id: uuid.UUID
    title: str
    version: int
    page: int
    section: str | None
    snippet: str
    classification: str
    # False when the answer did not reference it but it was retrieved.
    cited: bool


class ChatMessageOut(BaseModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    tool_calls: list[ToolCallRecord]
    citations: list[ChatCitation]
    model: str | None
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
    items: list[ChatToolOut]
