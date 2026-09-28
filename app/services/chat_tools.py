"""Tools the chat model may request.

Each tool declares a strict argument schema and the roles allowed to use it, and
calls the same tenant-scoped services as the REST API with the *requesting
user's* identity, so a tool can never see more than that user could.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.authorization import CurrentUser
from app.core.roles import KNOWLEDGE_READ_ROLES, TICKET_READ_ROLES
from app.domain.chat.model import ToolSpec
from app.schemas.chat import ChatCitation, ToolStatus
from app.schemas.tickets import Ticket, TicketFilters
from app.services.knowledge import KnowledgeService
from app.services.tickets import TicketNotAccessible, TicketService

# Longer than the citation-card snippet: the model answers from this text.
KNOWLEDGE_EXCERPT_LENGTH = 700
COMMENT_LENGTH = 600
NOT_FOUND = "Ticket not found or not accessible to this user."


class SourceBook:
    """Numbers knowledge passages across one answer so the model can cite [n]."""

    def __init__(self) -> None:
        self.citations: list[ChatCitation] = []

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


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    status: ToolStatus
    # What the model sees. Kept small: it fills the model's context window.
    data: dict[str, Any]
    summary: str
    ticket_ids: list[str] = field(default_factory=list)
    # Extra audit fields, e.g. the customer of a viewed ticket.
    audit: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChatTool:
    name: str
    label: str
    description: str
    arguments: type[BaseModel]
    roles: tuple[str, ...]
    needs: str  # "tickets" or "knowledge": the service that must be available
    run: Callable[[ToolContext, Any], Awaitable[ToolOutcome]]

    def spec(self) -> ToolSpec:
        schema = self.arguments.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return ToolSpec(self.name, self.description, schema)

    def available_to(self, context: ToolContext) -> bool:
        service = context.tickets if self.needs == "tickets" else context.knowledge
        return service is not None and bool(context.user.roles & set(self.roles))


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
    limit: int = Field(default=5, ge=1, le=10)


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
        "updated_at": ticket.updated_at.isoformat(),
    }


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


async def find_tickets(context: ToolContext, args: SearchTicketsArgs) -> ToolOutcome:
    assert context.tickets is not None
    filters = TicketFilters(
        query=args.query, status=args.status, priority=args.priority
    )
    page = await context.tickets.search(context.user, filters, 1, args.limit)
    ids = [ticket.id for ticket in page.items]
    return ToolOutcome(
        status="ok",
        data={
            "total_matches": page.total,
            "tickets": [_ticket_brief(ticket) for ticket in page.items],
        },
        summary=f"Found {_plural(page.total, 'ticket')}",
        ticket_ids=ids,
        audit={"returned_ids": ids, "total": page.total},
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
    passages = []
    for result in response.results:
        source = context.sources.add(
            ChatCitation(
                source=0,
                **result.citation.model_dump(),
                snippet=result.snippet,
                classification=result.classification,
                cited=False,
            )
        )
        passages.append(
            {
                "cite_as": f"[{source}]",
                "title": result.citation.title,
                "page": result.citation.page,
                "section": result.citation.section,
                "text": result.snippet,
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


# Each name starts with a different word. Ollama's tool-call parser (0.33) drops
# the model's call when two tool names share a leading word such as "search_".
TOOLS: tuple[ChatTool, ...] = (
    ChatTool(
        name="find_tickets",
        label="Search tickets",
        description=(
            "Search service desk tickets the user can access. Returns ID, subject, "
            "status, priority and site for each match."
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
