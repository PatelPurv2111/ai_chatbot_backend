import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.limits import ChatLimited
from app.core.metrics import (
    CHAT_ANSWER_SECONDS,
    CHAT_ANSWERS,
    CHAT_FEEDBACK,
    CHAT_TOOL_CALLS,
)
from app.core.roles import CHAT_ROLES
from app.domain.chat.model import ChatModelError, ModelMessage
from app.rag.embeddings.dense import Embedder
from app.repositories.chat import (
    ChatRepository,
    Feedback,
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
    FeedbackIn,
    FeedbackOut,
    SendMessageRequest,
    SendMessageResponse,
)
from app.services.audit import Auditor, get_auditor
from app.services.changes import (
    ChangeService,
    get_change_repository,
    get_ticket_writer,
)
from app.services.chat import (
    MODEL_UNAVAILABLE,
    PROMPT_VERSION,
    AssistantTurn,
    ChatOrchestrator,
    TextDelta,
    TextReset,
    ToolFinished,
    ToolStarted,
    get_chat_orchestrator,
    get_chat_repository,
    history_messages,
    title_from,
)
from app.services.chat_tools import SourceBook, ToolContext
from app.services.knowledge import (
    KnowledgeService,
    get_embedder,
    get_knowledge_service,
)
from app.services.similar import (
    SimilarIncidentService,
    get_similar_store,
    thresholds_from,
)
from app.services.tickets import TicketService, get_ticket_provider
from app.similarity.store import TicketVectorStore

router = APIRouter(prefix="/chat", tags=["chat"])
logger = structlog.get_logger()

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


def get_optional_similar_service(
    store: Annotated[TicketVectorStore, Depends(get_similar_store)],
    embedder: Annotated[Embedder, Depends(get_embedder)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SimilarIncidentService | None:
    try:
        provider = get_ticket_provider(settings)
    except HTTPException:
        return None
    return SimilarIncidentService(store, embedder, provider, thresholds_from(settings))


Similar = Annotated[
    SimilarIncidentService | None, Depends(get_optional_similar_service)
]


def get_optional_change_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChangeService | None:
    """The assistant may draft a change, never confirm or apply one."""
    try:
        provider = get_ticket_provider(settings)
    except HTTPException:
        return None
    writer = get_ticket_writer(provider, settings)
    if writer is None:
        return None
    return ChangeService(
        get_change_repository(settings), TicketService(provider), writer, settings
    )


Changes = Annotated[ChangeService | None, Depends(get_optional_change_service)]
Knowledge = Annotated[KnowledgeService, Depends(get_knowledge_service)]


def _session_out(record: SessionRecord) -> ChatSessionOut:
    return ChatSessionOut(
        id=record.id,
        title=record.title,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _message_out(
    record: MessageRecord, feedback: Feedback | None = None
) -> ChatMessageOut:
    return ChatMessageOut.model_validate(
        {
            "id": record.id,
            "role": record.role,
            "content": record.content,
            "tool_calls": record.tool_calls_json,
            "citations": record.citations_json,
            "model": record.model,
            "meta": record.meta_json,
            "feedback": (
                {"rating": feedback.rating, "note": feedback.note} if feedback else None
            ),
            "created_at": record.created_at,
        }
    )


def _answer_meta(
    turn: AssistantTurn, settings: Settings, request_id: str | None
) -> dict[str, Any]:
    """Everything needed to reproduce or compare this answer later."""
    return {
        **turn.diagnostics,
        "prompt_version": PROMPT_VERSION,
        "model": turn.model,
        "provider": settings.llm_provider,
        "temperature": settings.llm_temperature,
        "context_tokens": settings.llm_context_tokens,
        "max_tool_rounds": settings.chat_max_tool_rounds,
        "knowledge_min_similarity": settings.knowledge_min_similarity,
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model or None,
        "rounds": turn.rounds,
        "duration_ms": turn.duration_ms,
        "request_id": request_id,
    }


def _record_metrics(turn: AssistantTurn) -> None:
    CHAT_ANSWERS.inc(outcome="ok")
    CHAT_ANSWER_SECONDS.observe(turn.duration_ms / 1000)
    for call in turn.tool_calls:
        CHAT_TOOL_CALLS.inc(tool=call.name, status=call.status)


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
    user: ChatUser,
    orchestrator: Orchestrator,
    tickets: Tickets,
    knowledge: Knowledge,
    similar: Similar,
    changes: Changes,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChatToolList:
    response.headers["Cache-Control"] = "private, max-age=600"
    context = ToolContext(user, tickets, knowledge, SourceBook(), similar, changes)
    return ChatToolList(
        model=orchestrator.model_name,
        local=settings.llm_provider == "ollama",
        prompt_version=PROMPT_VERSION,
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
    ratings = await repository.feedback(user.subject, [m.id for m in messages])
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
        messages=[
            _message_out(message, ratings.get(message.id)) for message in messages
        ],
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


async def _prepare(
    body: SendMessageRequest,
    user: CurrentUser,
    repository: ChatRepository,
    audit: Auditor,
    settings: Settings,
) -> tuple[uuid.UUID, str | None, list[ModelMessage]]:
    """Session ID, title (set only for a new session) and history for a question."""
    if body.session_id is None:
        return uuid.uuid4(), title_from(body.content), []
    session = await _owned_session(repository, user, body.session_id, audit)
    recent = await repository.recent_messages(
        session.id, settings.chat_history_turns * 2
    )
    history = history_messages(recent)
    return session.id, None, history


async def _finish(
    turn: AssistantTurn,
    body: SendMessageRequest,
    user: CurrentUser,
    repository: ChatRepository,
    audit: Auditor,
    session_id: uuid.UUID,
    title: str | None,
    settings: Settings,
) -> SendMessageResponse:
    # Stored only once answered, so a failed model call leaves no half turn behind.
    session, (question, answer) = await repository.save_turn(
        user.subject,
        session_id,
        title,
        (
            NewMessage("user", body.content, [], [], None, {}),
            NewMessage(
                "assistant",
                turn.content,
                [call.model_dump(mode="json") for call in turn.tool_calls],
                [citation.model_dump(mode="json") for citation in turn.citations],
                turn.model,
                _answer_meta(turn, settings, audit.request_id),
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


_GREETING_REPLIES: dict[str, str] = {
    "good morning": (
        "Good morning! Hope your shift is going smoothly. I can help you look up "
        "tickets, search knowledge procedures, or draft ticket changes—"
        "what can I help you with?"
    ),
    "good afternoon": (
        "Good afternoon! Ready to assist with tickets, knowledge procedures, or "
        "change drafts. What are you working on?"
    ),
    "good evening": (
        "Good evening! Let me know if you need help checking tickets, searching "
        "procedures, or drafting a change."
    ),
    "hello": (
        "Hello! I'm your Service Assistant. Need help checking a ticket, finding "
        "a procedure, or drafting a change?"
    ),
    "hi": (
        "Hi there! I'm your Service Assistant. What ticket, alarm, or procedure "
        "can I help you with today?"
    ),
    "hii": (
        "Hi there! I'm your Service Assistant. What ticket, alarm, or procedure "
        "can I help you with today?"
    ),
    "helo": (
        "Hello! I'm your Service Assistant. Need help checking a ticket, finding "
        "a procedure, or drafting a change?"
    ),
    "hey": (
        "Hey! I'm your Service Assistant. What ticket, alarm, or procedure "
        "can I help you with today?"
    ),
    "howdy": (
        "Hey! I'm your Service Assistant. What ticket, alarm, or procedure "
        "can I help you with today?"
    ),
    "greetings": (
        "Hello! I'm your Service Assistant. Need help checking a ticket, finding "
        "a procedure, or drafting a change?"
    ),
}
_PLEASANTRY_WORDS = frozenset(
    {"thanks", "thank you", "thx", "ty", "ok", "okay", "got it", "cool", "great"}
)


def _fast_greeting_reply(text: str) -> str | None:
    """Return an instant reply for pure greetings/pleasantries, or None for LLM."""
    normalized = " ".join(text.strip().lower().rstrip("!?.,").split())
    if normalized in _GREETING_REPLIES:
        return _GREETING_REPLIES[normalized]
    if normalized in _PLEASANTRY_WORDS:
        return (
            "You're welcome! Let me know if you need help "
            "with any tickets, procedures, or changes."
        )
    return None


@router.post(
    "/messages", response_model=SendMessageResponse, dependencies=[ChatLimited]
)
async def send_message(
    body: SendMessageRequest,
    user: ChatUser,
    repository: Repository,
    orchestrator: Orchestrator,
    tickets: Tickets,
    knowledge: Knowledge,
    similar: Similar,
    changes: Changes,
    audit: Audit,
    settings: Annotated[Settings, Depends(get_settings)],
) -> SendMessageResponse:
    session_id, title, history = await _prepare(body, user, repository, audit, settings)
    fast_reply = _fast_greeting_reply(body.content)
    if fast_reply is not None:
        turn = AssistantTurn(
            content=fast_reply,
            tool_calls=[],
            citations=[],
            model="fast-path",
            rounds=0,
            duration_ms=1,
        )
    else:
        context = ToolContext(user, tickets, knowledge, SourceBook(), similar, changes)
        turn = await orchestrator.answer(
            context, audit, session_id, history, body.content
        )
    response = await _finish(
        turn, body, user, repository, audit, session_id, title, settings
    )
    _record_metrics(turn)
    return response


def _line(event: dict[str, Any]) -> bytes:
    return (json.dumps(event, ensure_ascii=False, default=str) + "\n").encode()


@router.post(
    "/messages/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {}}}},
    dependencies=[ChatLimited],
)
async def stream_message(
    body: SendMessageRequest,
    user: ChatUser,
    repository: Repository,
    orchestrator: Orchestrator,
    tickets: Tickets,
    knowledge: Knowledge,
    similar: Similar,
    changes: Changes,
    audit: Audit,
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    """The same turn as ``POST /messages``, streamed as newline-delimited JSON.

    Events: ``session``, ``tool_started``, ``tool_finished``, ``delta`` (answer
    text), ``reset`` (discard streamed text), then ``done`` with the stored
    messages, or ``error``. Errors after streaming starts arrive as an event
    because the 200 status has already been sent.
    """
    # Checks that can fail with a status code run before the stream starts.
    session_id, title, history = await _prepare(body, user, repository, audit, settings)
    context = ToolContext(user, tickets, knowledge, SourceBook(), similar, changes)

    async def events() -> AsyncIterator[bytes]:
        yield _line({"type": "session", "session_id": str(session_id)})
        fast_reply = _fast_greeting_reply(body.content)
        if fast_reply is not None:
            # Preserve the brief pause for the working indicator (~1.1s).
            # then stream word-by-word over ~1s for a natural AI typing feel.
            await asyncio.sleep(1.1)
            words = fast_reply.split(" ")
            for i, word in enumerate(words):
                chunk = word if i == 0 else f" {word}"
                yield _line({"type": "delta", "text": chunk})
                await asyncio.sleep(0.035)
            turn = AssistantTurn(
                content=fast_reply,
                tool_calls=[],
                citations=[],
                model="fast-path",
                rounds=0,
                duration_ms=1100 + len(words) * 35,
            )
            response = await _finish(
                turn, body, user, repository, audit, session_id, title, settings
            )
            _record_metrics(turn)
            yield _line({"type": "done", "response": response.model_dump(mode="json")})
            return
        try:
            async for event in orchestrator.run(
                context, audit, session_id, history, body.content
            ):
                if isinstance(event, ToolStarted):
                    yield _line(
                        {
                            "type": "tool_started",
                            "id": event.id,
                            "name": event.name,
                            "arguments": event.arguments,
                        }
                    )
                elif isinstance(event, ToolFinished):
                    yield _line(
                        {
                            "type": "tool_finished",
                            "call": event.record.model_dump(mode="json"),
                            "citations": [
                                c.model_dump(mode="json") for c in event.citations
                            ],
                        }
                    )
                elif isinstance(event, TextDelta):
                    yield _line({"type": "delta", "text": event.text})
                elif isinstance(event, TextReset):
                    yield _line({"type": "reset"})
                else:
                    response = await _finish(
                        event.turn,
                        body,
                        user,
                        repository,
                        audit,
                        session_id,
                        title,
                        settings,
                    )
                    _record_metrics(event.turn)
                    yield _line(
                        {"type": "done", "response": response.model_dump(mode="json")}
                    )
        except ChatModelError as exc:
            CHAT_ANSWERS.inc(outcome="model_error")
            logger.error("chat_model_failed", error=str(exc))
            yield _line({"type": "error", "detail": MODEL_UNAVAILABLE})
        except HTTPException as exc:  # e.g. the audit log became unavailable
            CHAT_ANSWERS.inc(outcome="error")
            yield _line({"type": "error", "detail": exc.detail})
        except Exception as exc:
            CHAT_ANSWERS.inc(outcome="error")
            logger.exception("chat_stream_failed", error=str(exc))
            yield _line({"type": "error", "detail": "Something went wrong. Try again."})

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        # Stop proxies from buffering the stream.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


FEEDBACK_NOT_FOUND = "Answer not found"


@router.put("/messages/{message_id}/feedback", response_model=FeedbackOut)
async def rate_answer(
    message_id: uuid.UUID,
    body: FeedbackIn,
    user: ChatUser,
    repository: Repository,
    audit: Audit,
) -> FeedbackOut:
    """Rate one of your own answers. Rating again replaces the earlier rating."""
    answer = await repository.assistant_message(user.subject, message_id)
    if answer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FEEDBACK_NOT_FOUND)
    await repository.set_feedback(
        user.subject, message_id, Feedback(body.rating, body.note)
    )
    await audit.record(
        "chat.feedback",
        user,
        resource_type="chat_message",
        resource_id=str(message_id),
        payload={
            "rating": body.rating,
            "has_note": body.note is not None,
            "prompt_version": answer.meta_json.get("prompt_version"),
            "model": answer.model,
        },
    )
    CHAT_FEEDBACK.inc(rating=body.rating)
    return FeedbackOut(rating=body.rating, note=body.note)


@router.delete(
    "/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT
)
async def clear_rating(
    message_id: uuid.UUID, user: ChatUser, repository: Repository, audit: Audit
) -> Response:
    if await repository.assistant_message(user.subject, message_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FEEDBACK_NOT_FOUND)
    await repository.set_feedback(user.subject, message_id, None)
    await audit.record(
        "chat.feedback.clear",
        user,
        resource_type="chat_message",
        resource_id=str(message_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
