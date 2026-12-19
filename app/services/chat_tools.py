"""Tools the chat model may request.

Each tool declares a strict argument schema and the roles allowed to use it, and
calls the same tenant-scoped services as the REST API with the *requesting
user's* identity, so a tool can never see more than that user could.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.authorization import CurrentUser
from app.core.roles import (
    KNOWLEDGE_READ_ROLES,
    TICKET_DRAFT_ROLES,
    TICKET_READ_ROLES,
)
from app.domain.changes.policy import COMMENT_MAX_LENGTH, POLICIES, REASON_MAX_LENGTH
from app.domain.chat.model import ToolSpec
from app.schemas.changes import ChangeDraftIn
from app.schemas.chat import ChatCitation, ToolStatus
from app.schemas.tickets import Ticket, TicketFilters
from app.services.changes import ChangeService
from app.services.knowledge import KnowledgeService
from app.services.similar import SimilarIncidentService, SimilarUnavailable
from app.services.tickets import TicketNotAccessible, TicketService

# User-visible citation snippets stay short; the model receives the full retrieved
# chunk so key facts later in a passage are not lost before answer generation.
CITATION_SNIPPET_LENGTH = 140
KNOWLEDGE_EXCERPT_LENGTH = 700
COMMENT_LENGTH = 600
NOT_FOUND = "Ticket not found or not accessible to this user."


class SourceBook:
    """Numbers knowledge passages across one answer so the model can cite [n]."""

    def __init__(self) -> None:
        self.citations: list[ChatCitation] = []
        self.passages: dict[str, str] = {}
        self.retrieval_diagnostics: dict[str, Any] = {}
        self.tool_results: dict[str, str] = {}

    def add(self, citation: ChatCitation) -> int:
        for existing in self.citations:
            if (existing.document_id, existing.page, existing.snippet) == (
                citation.document_id,
                citation.page,
                citation.snippet,
            ):
                return existing.source
        numbered = citation.model_copy(update={"source": len(self.citations) + 1})
        self.citations.append(numbered)
        return numbered.source


@dataclass(frozen=True, slots=True)
class ToolContext:
    user: CurrentUser
    tickets: TicketService | None
    knowledge: KnowledgeService | None
    sources: SourceBook
    similar: SimilarIncidentService | None = None
    changes: ChangeService | None = None


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    status: ToolStatus
    # What the model sees. Kept small: it fills the model's context window.
    data: dict[str, Any]
    summary: str
    ticket_ids: list[str] = field(default_factory=list)
    # Extra audit fields, e.g. the customer of a viewed ticket.
    audit: dict[str, Any] = field(default_factory=dict)
    # A change the assistant drafted, for the UI to show as a pending card.
    change_id: str | None = None


@dataclass(frozen=True, slots=True)
class ChatTool:
    name: str
    label: str
    description: str
    arguments: type[BaseModel]
    roles: tuple[str, ...]
    # The service that must be available: "tickets", "knowledge" or "similar".
    needs: str
    run: Callable[[ToolContext, Any], Awaitable[ToolOutcome]]

    @property
    def source_group(self) -> str:
        return "knowledge" if self.needs == "knowledge" else "tickets"

    def spec(self) -> ToolSpec:
        schema = self.arguments.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return ToolSpec(self.name, self.description, schema)

    def available_to(self, context: ToolContext) -> bool:
        if not context.user.roles.intersection(self.roles):
            return False
        if self.needs == "changes":
            if context.changes is None:
                return False
            policy = context.changes.policy(context.user)
            return policy.enabled and any(action.allowed for action in policy.actions)
        services = {
            "tickets": context.tickets,
            "knowledge": context.knowledge,
            "similar": context.similar,
            "changes": context.changes,
        }
        return services[self.needs] is not None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


TicketIdField = Field(
    min_length=1,
    max_length=64,
    pattern=r"^[A-Za-z0-9_-]+$",
    description="Ticket ID exactly as shown, e.g. INC-1035.",
)


class SearchTicketsArgs(Strict):
    query: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "One or two keywords matched against ticket ID, subject and category, "
            "e.g. 'VPN' or 'firewall'. Omit to list recent tickets."
        ),
    )
    status: str | None = Field(
        default=None,
        max_length=64,
        description="Exact status filter: Open, In progress or Resolved.",
    )
    priority: str | None = Field(
        default=None,
        max_length=64,
        description="Exact priority filter: Critical, High, Medium or Low.",
    )
    limit: int = Field(default=8, ge=1, le=100)
    page: int = Field(default=1, ge=1)
    fields: list[Literal["id", "subject", "status", "priority", "category"]] | None = (
        None
    )
    sort_by: Literal["recent", "id"] = "recent"


class TicketArgs(Strict):
    ticket_id: str = TicketIdField


class SearchKnowledgeArgs(Strict):
    query: str = Field(
        min_length=2,
        max_length=300,
        description="A natural-language question or key phrase, e.g. an error code.",
    )


def _ticket_brief(ticket: Ticket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "subject": ticket.subject,
        "status": ticket.status,
        "priority": ticket.priority,
        "customer_id": ticket.customer_id,
        "site_id": ticket.site_id,
        "requester": ticket.requester,
        "updated_at": ticket.updated_at.isoformat(),
    }


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


async def find_tickets(context: ToolContext, args: SearchTicketsArgs) -> ToolOutcome:
    assert context.tickets is not None
    filters = TicketFilters(
        query=args.query, status=args.status, priority=args.priority
    )
    page = await context.tickets.search(
        context.user, filters, args.page, args.limit, sort_by_id=args.sort_by == "id"
    )
    ids = [ticket.id for ticket in page.items]
    fields = (
        list(dict.fromkeys(["id", *args.fields])) if args.fields is not None else None
    )
    rows = [
        {field: getattr(ticket, field) for field in fields}
        if fields is not None
        else _ticket_brief(ticket)
        for ticket in page.items
    ]
    return ToolOutcome(
        status="ok",
        data={
            "total_matches": page.total,
            "tickets": rows,
            "page": page.page,
            "page_size": page.page_size,
            "returned_count": len(rows),
            "has_more": page.page * page.page_size < page.total,
        },
        summary=f"Returned {len(rows)} of {page.total} tickets (page {page.page})",
        ticket_ids=ids,
        audit={
            "returned_ids": ids,
            "total": page.total,
            "page": page.page,
            "page_size": page.page_size,
        },
    )


async def get_ticket(context: ToolContext, args: TicketArgs) -> ToolOutcome:
    assert context.tickets is not None
    try:
        ticket = await context.tickets.get(context.user, args.ticket_id)
    except TicketNotAccessible:
        # Same answer for "missing" and "not yours", as in the REST API.
        return ToolOutcome("not_found", {"error": NOT_FOUND}, "Ticket not found")
    return ToolOutcome(
        status="ok",
        data={
            **_ticket_brief(ticket),
            "category": ticket.category,
            "requester": ticket.requester,
            "summary": ticket.summary,
        },
        summary=f"Opened {ticket.id}",
        ticket_ids=[ticket.id],
        audit={"customer_id": ticket.customer_id, "site_id": ticket.site_id},
    )


async def read_ticket_comments(context: ToolContext, args: TicketArgs) -> ToolOutcome:
    assert context.tickets is not None
    try:
        ticket = await context.tickets.get(context.user, args.ticket_id)
        comments = await context.tickets.comments(context.user, ticket.id)
    except TicketNotAccessible:
        return ToolOutcome("not_found", {"error": NOT_FOUND}, "Ticket not found")
    return ToolOutcome(
        status="ok",
        data={
            "ticket_id": ticket.id,
            "comments": [
                {
                    "author": comment.author,
                    "created_at": comment.created_at.isoformat(),
                    "body": comment.body[:COMMENT_LENGTH],
                }
                for comment in comments
            ],
        },
        summary=f"Read {_plural(len(comments), 'comment')} on {ticket.id}",
        ticket_ids=[ticket.id],
        audit={
            "customer_id": ticket.customer_id,
            "site_id": ticket.site_id,
            "count": len(comments),
        },
    )


async def search_knowledge(
    context: ToolContext, args: SearchKnowledgeArgs
) -> ToolOutcome:
    assert context.knowledge is not None
    response = await context.knowledge.search(
        context.user, " ".join(args.query.split()), 4, KNOWLEDGE_EXCERPT_LENGTH
    )
    context.sources.retrieval_diagnostics = response.diagnostics
    passages = []
    for result in response.results:
        citation_snippet = (
            result.snippet[:CITATION_SNIPPET_LENGTH].rstrip() + "..."
            if len(result.snippet) > CITATION_SNIPPET_LENGTH
            else result.snippet
        )
        source = context.sources.add(
            ChatCitation(
                source=0,
                **result.citation.model_dump(),
                snippet=citation_snippet,
                classification=result.classification,
                cited=False,
            )
        )
        context.sources.passages[f"p{source}"] = (
            f"Document: {result.citation.title}\nVersion: {result.citation.version}\n"
            f"Page: {result.citation.page}\nSection: {result.citation.section or ''}\n"
            + (result.text[:4000] if result.text else result.snippet)
        )
        passages.append(
            {
                "cite_as": f"[{source}]",
                "title": result.citation.title,
                "page": result.citation.page,
                "section": result.citation.section,
                "text": result.text[:4000] if result.text else result.snippet,
            }
        )
    return ToolOutcome(
        status="ok",
        data={"passages": passages}
        if passages
        else {
            "passages": [],
            "note": "No approved document the user can access answers this.",
        },
        summary=f"Found {_plural(len(passages), 'passage')}",
        audit={
            "results": [
                {"document_id": str(r.citation.document_id), "page": r.citation.page}
                for r in response.results
            ]
        },
    )


async def similar_incidents(context: ToolContext, args: TicketArgs) -> ToolOutcome:
    assert context.similar is not None
    try:
        result = await context.similar.similar(context.user, args.ticket_id, 3)
    except TicketNotAccessible:
        return ToolOutcome("not_found", {"error": NOT_FOUND}, "Ticket not found")
    except SimilarUnavailable:
        return ToolOutcome(
            "error",
            {"error": "Similar-incident search is temporarily unavailable."},
            "Source unavailable",
        )
    ids = [item.ticket.id for item in result.items]
    return ToolOutcome(
        status="ok",
        data={
            "ticket_id": result.ticket_id,
            "similar": [
                {
                    "id": item.ticket.id,
                    "subject": item.ticket.subject,
                    "status": item.ticket.status,
                    "what_happened": item.ticket.summary,
                    "confidence": item.confidence,
                    "why_similar": item.reasons,
                }
                for item in result.items
            ],
        }
        if ids
        else {
            "similar": [],
            "note": "No similar past tickets within the user's access.",
        },
        summary=f"Found {_plural(len(ids), 'similar ticket')}",
        ticket_ids=[result.ticket_id, *ids],
        audit={"returned_ids": ids},
    )


class DraftChangeArgs(Strict):
    ticket_id: str = TicketIdField
    action: Literal["add_comment", "set_status", "set_priority"] = Field(
        description=(
            "add_comment to add a work note, set_status to move the ticket, "
            "set_priority to change its priority."
        )
    )
    value: str = Field(
        min_length=1,
        max_length=COMMENT_MAX_LENGTH,
        description=(
            "The comment text, or the exact new status (Open, In progress, "
            "Resolved) or priority (Critical, High, Medium, Low)."
        ),
    )
    reason: str | None = Field(
        default=None,
        max_length=REASON_MAX_LENGTH,
        description="Why the change is needed. Required for status and priority.",
    )


async def draft_ticket_change(
    context: ToolContext, args: DraftChangeArgs
) -> ToolOutcome:
    """Write down a proposed change. The assistant never confirms or applies it."""
    assert context.changes is not None
    try:
        record, _ = await context.changes.draft(
            context.user,
            ChangeDraftIn(
                ticket_id=args.ticket_id,
                action=args.action,
                value=args.value,
                reason=args.reason,
            ),
            idempotency_key=None,
            via="assistant",
        )
    except HTTPException as exc:
        # Refusals (no access, wrong role, bad value) are told to the model plainly
        # so it can explain them, never retried around.
        return ToolOutcome("error", {"error": str(exc.detail)}, "Change not drafted")
    needs_approval = POLICIES[record.action].requires_approval
    waiting = (
        "The user must confirm it, and then another person must approve it."
        if needs_approval
        else "The user must confirm it."
    )
    return ToolOutcome(
        status="ok",
        data={
            "drafted": True,
            "change_id": str(record.id),
            "ticket_id": record.ticket_id,
            "action": record.action,
            "value": record.value,
            "previous_value": record.previous_value,
            "nothing_changed_yet": waiting,
        },
        summary=f"Drafted a change to {record.ticket_id}",
        ticket_ids=[record.ticket_id],
        audit={"change_id": str(record.id), "action": record.action},
        change_id=str(record.id),
    )


# Each name starts with a different word. Ollama's tool-call parser (0.33) drops
# the model's call when two tool names share a leading word such as "search_".
TOOLS: tuple[ChatTool, ...] = (
    ChatTool(
        name="find_tickets",
        label="Search tickets",
        description=(
            "Search service desk tickets the user can access. Returns ID, subject, "
            "status, priority and site by default. For lists use page, limit "
            "(50 per page), sort_by=id and fields for the needed columns. "
            "Returns total matches and has_more; a page is not the complete list. "
            "Category is available via fields."
        ),
        arguments=SearchTicketsArgs,
        roles=TICKET_READ_ROLES,
        needs="tickets",
        run=find_tickets,
    ),
    ChatTool(
        name="ticket_details",
        label="Open a ticket",
        description="Get full details of one ticket, including its summary.",
        arguments=TicketArgs,
        roles=TICKET_READ_ROLES,
        needs="tickets",
        run=get_ticket,
    ),
    ChatTool(
        name="read_ticket_comments",
        label="Read ticket comments",
        description="Get the comment history (work notes) of one ticket.",
        arguments=TicketArgs,
        roles=TICKET_READ_ROLES,
        needs="tickets",
        run=read_ticket_comments,
    ),
    ChatTool(
        name="similar_incidents",
        label="Find similar incidents",
        description=(
            "Find past tickets similar to one ticket, with how they were resolved and "
            "why they match. Use for 'have we seen this before' questions."
        ),
        arguments=TicketArgs,
        roles=TICKET_READ_ROLES,
        needs="similar",
        run=similar_incidents,
    ),
    ChatTool(
        name="draft_ticket_change",
        label="Draft a ticket change",
        description=(
            "Write down a proposed change to a ticket: a comment, a new status or a "
            "new priority. This only drafts it. Nothing is changed until the user "
            "confirms it in the app, and status and priority also need a second "
            "person's approval. Use only when the user clearly asks for the change. "
            "Permissions depend on the ticket category and are checked by the backend. "
            "For add_comment, value is the exact note. For set_status or set_priority, "
            "value must be an allowed option and a reason is required. Ask for missing "
            "information. Never create or assign a ticket with this tool."
        ),
        arguments=DraftChangeArgs,
        roles=TICKET_DRAFT_ROLES,
        needs="changes",
        run=draft_ticket_change,
    ),
    ChatTool(
        name="search_knowledge",
        label="Search knowledge",
        description=(
            "Search approved runbooks, procedures and policies. Each passage has a "
            "source number to cite as [n]."
        ),
        arguments=SearchKnowledgeArgs,
        roles=KNOWLEDGE_READ_ROLES,
        needs="knowledge",
        run=search_knowledge,
    ),
)
