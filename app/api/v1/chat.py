import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.roles import CHAT_ROLES
from app.repositories.chat import (
    ChatRepository,
    MessageRecord,
    NewMessage,
    SessionRecord,
)
from app.schemas.chat import (
    ChatMessageOut,
    ChatSessionDetail,
    ChatSessionList,
    ChatSessionOut,
    ChatToolList,
    ChatToolOut,
    SendMessageRequest,
    SendMessageResponse,
)
from app.services.audit import Auditor, get_auditor
from app.services.chat import (
    ChatOrchestrator,
    get_chat_orchestrator,
    get_chat_repository,
    history_messages,
    title_from,
)
from app.services.chat_tools import SourceBook, ToolContext
from app.services.knowledge import KnowledgeService, get_knowledge_service
from app.services.tickets import TicketService, get_ticket_provider

router = APIRouter(prefix="/chat", tags=["chat"])

ChatUser = Annotated[CurrentUser, Depends(require_roles(*CHAT_ROLES))]
Repository = Annotated[ChatRepository, Depends(get_chat_repository)]
Orchestrator = Annotated[ChatOrchestrator, Depends(get_chat_orchestrator)]
Audit = Annotated[Auditor, Depends(get_auditor)]

NOT_FOUND = "Conversation not found"


def get_optional_ticket_service(
    settings: Settings = Depends(get_settings),
) -> TicketService | None:
    """Chat still answers knowledge questions when no ticket system is configured."""
    try:
        return TicketService(get_ticket_provider(settings))
    except HTTPException:
        return None


Tickets = Annotated[TicketService | None, Depends(get_optional_ticket_service)]
Knowledge = Annotated[KnowledgeService, Depends(get_knowledge_service)]


def _session_out(record: SessionRecord) -> ChatSessionOut:
    return ChatSessionOut(
        id=record.id,
        title=record.title,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _message_out(record: MessageRecord) -> ChatMessageOut:
    return ChatMessageOut.model_validate(
        {
            "id": record.id,
            "role": record.role,
            "content": record.content,
            "tool_calls": record.tool_calls_json,
            "citations": record.citations_json,
            "model": record.model,
            "created_at": record.created_at,
        }
    )


async def _owned_session(
    repository: ChatRepository, user: CurrentUser, session_id: uuid.UUID, audit: Auditor
) -> SessionRecord:
    session = await repository.session(user.subject, session_id)
    if session is None:
        await audit.record(
            "chat.session.view",
            user,
            outcome="denied",
            resource_type="chat_session",
            resource_id=str(session_id),
        )
        # Same answer for "missing" and "someone else's".
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    return session


@router.get("/tools", response_model=ChatToolList)
async def list_tools(
    user: ChatUser, orchestrator: Orchestrator, tickets: Tickets, knowledge: Knowledge
) -> ChatToolList:
    context = ToolContext(user, tickets, knowledge, SourceBook())
    return ChatToolList(
        model=orchestrator.model_name,
        items=[
            ChatToolOut(name=tool.name, label=tool.label, description=tool.description)
            for tool in orchestrator.allowed_tools(context)
        ],
    )


@router.get("/sessions", response_model=ChatSessionList)
async def list_sessions(user: ChatUser, repository: Repository) -> ChatSessionList:
    return ChatSessionList(
        items=[
            _session_out(record) for record in await repository.sessions(user.subject)
        ]
    )


@router.get("/sessions/{session_id}", response_model=ChatSessionDetail)
async def session_detail(
    session_id: uuid.UUID, user: ChatUser, repository: Repository, audit: Audit
) -> ChatSessionDetail:
    session = await _owned_session(repository, user, session_id, audit)
    messages = await repository.messages(session.id)
    # History can contain ticket data, so reopening it is audited like a lookup.
    await audit.record(
        "chat.session.view",
        user,
        resource_type="chat_session",
        resource_id=str(session.id),
        payload={"messages": len(messages)},
    )
    return ChatSessionDetail(
        **_session_out(session).model_dump(),
        messages=[_message_out(message) for message in messages],
    )


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: uuid.UUID, user: ChatUser, repository: Repository, audit: Audit
) -> Response:
    await _owned_session(repository, user, session_id, audit)
    await repository.delete(user.subject, session_id)
    await audit.record(
        "chat.session.delete",
        user,
        resource_type="chat_session",
        resource_id=str(session_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/messages", response_model=SendMessageResponse)
async def send_message(
    body: SendMessageRequest,
    user: ChatUser,
    repository: Repository,
    orchestrator: Orchestrator,
    tickets: Tickets,
    knowledge: Knowledge,
    audit: Audit,
    settings: Annotated[Settings, Depends(get_settings)],
) -> SendMessageResponse:
    if body.session_id is None:
        session_id, title, history = uuid.uuid4(), title_from(body.content), []
    else:
        session = await _owned_session(repository, user, body.session_id, audit)
        session_id, title = session.id, None
        history = history_messages(
            await repository.messages(session.id), settings.chat_history_turns
        )

    context = ToolContext(user, tickets, knowledge, SourceBook())
    turn = await orchestrator.answer(context, audit, session_id, history, body.content)

    # Stored only once answered, so a failed model call leaves no half turn behind.
    session, (question, answer) = await repository.save_turn(
        user.subject,
        session_id,
        title,
        (
            NewMessage("user", body.content, [], [], None),
            NewMessage(
                "assistant",
                turn.content,
                [call.model_dump(mode="json") for call in turn.tool_calls],
                [citation.model_dump(mode="json") for citation in turn.citations],
                turn.model,
            ),
        ),
    )
    await audit.record(
        "chat.message",
        user,
        resource_type="chat_session",
        resource_id=str(session.id),
        payload={
            "model": turn.model,
            "new_session": title is not None,
            "tool_calls": [
                {"id": call.id, "tool": call.name, "status": call.status}
                for call in turn.tool_calls
            ],
            "citations": [c.source for c in turn.citations if c.cited],
        },
    )
    return SendMessageResponse(
        session=_session_out(session),
        user_message=_message_out(question),
        assistant_message=_message_out(answer),
    )
