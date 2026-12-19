import asyncio
import json
import uuid

import pytest

from app.core.development_identities import DEVELOPMENT_USERS
from app.domain.chat.model import ModelMessage, ModelReply
from app.integrations.development.tickets import TICKETS, DevelopmentTicketProvider
from app.services.audit import Auditor
from app.services.chat import ChatOrchestrator
from app.services.chat_tools import SourceBook, ToolContext
from app.services.source_planning import BASIS_QUESTION, choose_route
from app.services.tickets import TicketService
from tests.conftest import MemoryAuditRecorder
from tests.unit.test_chat import ScriptedModel, call
from tests.unit.test_reliable_rag import StructuredModel

QUESTION = (
    "list all the tickets numbers that are present only ticket number "
    "and then classify them in a table"
)


class NoDocuments:
    async def search(self, *args, **kwargs):
        raise AssertionError("Ticket requests must not search documents")


def context(provider=None, user=None):
    return ToolContext(
        user or DEVELOPMENT_USERS["nikunj"],
        TicketService(provider or DevelopmentTicketProvider()),
        NoDocuments(),
        SourceBook(),
    )


async def run(question, *, history=(), provider=None, model=None, user=None):
    orch = ChatOrchestrator(
        model or StructuredModel(),
        max_tool_rounds=4,
        tool_timeout_seconds=2,
        retrieval_first=True,
        evidence_validation=True,
    )
    return [
        e
        async for e in orch.run(
            context(provider, user),
            Auditor(MemoryAuditRecorder(), "test"),
            uuid.uuid4(),
            history,
            question,
        )
    ]


@pytest.mark.parametrize(
    "history",
    [
        [],
        [
            ModelMessage("user", "What is the NetFlow port?"),
            ModelMessage("assistant", "The runbook says UDP 2055."),
        ],
    ],
)
def test_exact_request_asks_classification_without_tools_or_model(history):
    result = asyncio.run(run(QUESTION, history=history))
    assert result[-1].turn.content == BASIS_QUESTION
    assert result[-1].turn.rounds == 0
    assert result[-1].turn.tool_calls == []
    assert result[-1].turn.diagnostics["source_plan"]["ticket_filters"]["query"] is None


@pytest.mark.parametrize("basis", ["category", "status", "priority"])
def test_classification_followup_uses_only_requested_columns(basis):
    first = asyncio.run(run(QUESTION))[-1].turn
    previous = ModelMessage(
        "assistant", first.content, operation_metadata=first.diagnostics["source_plan"]
    )
    events = asyncio.run(run("by " + basis, history=[previous]))
    turn = events[-1].turn
    assert turn.content.startswith("| Ticket number | " + basis.title() + " |")
    assert "Subject" not in turn.content
    assert [r.name for r in turn.tool_calls] == ["find_tickets"]
    assert turn.tool_calls[0].arguments["fields"] == ["id", basis]
    assert turn.tool_calls[0].arguments["limit"] == 50
    assert turn.rounds == 0
    assert all(r.cited is False for r in turn.citations)


def test_relative_clause_and_keyword_filters_use_current_records():
    for question, query in [
        ("List tickets that are open", None),
        ("Find VPN tickets", "VPN"),
    ]:
        plan = asyncio.run(choose_route(StructuredModel(), question, [], [], []))
        assert plan.route == "tickets"
        assert plan.operation == "list"
        assert plan.ticket_filters.query == query
    plan = asyncio.run(
        choose_route(StructuredModel(), "List tickets that are open", [], [], [])
    )
    assert plan.ticket_filters.status == "Open"


def test_listing_without_classification_does_not_ask_for_basis():
    turn = asyncio.run(run("List all ticket numbers"))[-1].turn
    assert turn.tool_calls[0].name == "find_tickets"
    assert BASIS_QUESTION not in turn.content
    assert "Showing " in turn.content


def test_document_question_about_tickets_is_not_a_ticket_list():
    model = StructuredModel(
        {
            "route": "knowledge",
            "query": "approved ticket priority policy",
            "clarification": "",
        }
    )
    plan = asyncio.run(
        choose_route(
            model,
            "What does the approved ticket-priority policy say?",
            [],
            [],
            [],
            tool_catalog=[
                {"name": "search_knowledge", "description": "Approved policies"}
            ],
        )
    )
    assert plan.route == "knowledge"


class ManyTickets(DevelopmentTicketProvider):
    def __init__(self, n=123):
        base = TICKETS[0]
        self.items = [
            base.model_copy(
                update={
                    "id": f"INC-{i:04}",
                    "customer_id": "customer-alpha",
                    "site_id": "alpha-north",
                    "category": "Network",
                }
            )
            for i in range(1, n + 1)
        ]

    async def search(self, filters, customer_ids):
        return [
            t
            for t in reversed(self.items)
            if t.customer_id in customer_ids
            and (not filters.query or filters.query.casefold() in t.subject.casefold())
            and (not filters.status or t.status == filters.status)
            and (not filters.priority or t.priority == filters.priority)
        ]

    async def all(self):
        raise AssertionError("Never use the unfiltered all() provider method")


def test_pagination_roundtrips_saved_state_and_never_claims_complete_page():
    provider = ManyTickets()
    first = asyncio.run(run("List all ticket numbers only", provider=provider))[-1].turn
    assert "Showing 1–50 of 123" in first.content
    assert len(first.tool_calls[0].ticket_ids) == 50
    assert first.tool_calls[0].ticket_ids == [f"INC-{i:04}" for i in range(1, 51)]
    previous = ModelMessage(
        "assistant",
        first.content,
        operation_metadata=json.loads(json.dumps(first.diagnostics["source_plan"])),
    )
    second = asyncio.run(run("next page", provider=provider, history=[previous]))[
        -1
    ].turn
    assert "Showing 51–100 of 123" in second.content
    assert second.tool_calls[0].ticket_ids[0] == "INC-0051"
    third = asyncio.run(
        run(
            "next page",
            provider=provider,
            history=[
                ModelMessage(
                    "assistant",
                    second.content,
                    operation_metadata=second.diagnostics["source_plan"],
                )
            ],
        )
    )[-1].turn
    assert "Showing 101–123 of 123" in third.content
    assert 'Ask "next page"' not in third.content


def test_next_page_rechecks_current_access():
    first = asyncio.run(run("List all ticket numbers only", provider=ManyTickets()))[
        -1
    ].turn
    from dataclasses import replace

    restricted = replace(DEVELOPMENT_USERS["nikunj"], site_ids=frozenset())
    next_turn = asyncio.run(
        run(
            "next page",
            provider=ManyTickets(),
            user=restricted,
            history=[
                ModelMessage(
                    "assistant",
                    first.content,
                    operation_metadata=first.diagnostics["source_plan"],
                )
            ],
        )
    )[-1].turn
    assert next_turn.tool_calls[0].ticket_ids == []
    assert "No matching tickets" in next_turn.content


def test_empty_and_failed_ticket_lookups_do_not_fall_back_to_documents():
    empty = asyncio.run(run("List all ticket numbers", provider=ManyTickets(0)))[
        -1
    ].turn
    assert "No matching tickets" in empty.content
    from app.domain.tickets.provider import TicketProviderError

    class Failed(ManyTickets):
        async def search(self, *args, **kwargs):
            raise TicketProviderError("offline")

    failed = asyncio.run(run("List all ticket numbers", provider=Failed()))[-1].turn
    assert "ticket source" in failed.content
    assert [r.name for r in failed.tool_calls] == ["find_tickets"]


def test_executor_does_not_offer_or_execute_knowledge_on_ticket_route():
    class Model(ScriptedModel):
        async def stream(self, messages, tools):
            assert "search_knowledge" not in {t.name for t in tools}
            async for event in super().stream(messages, tools):
                yield event

    model = Model(
        ModelReply("", (call("search_knowledge", {"query": "irrelevant"}),)),
        ModelReply("Done."),
    )
    # Draft requests retain model tool selection, but only within the ticket family.
    result = asyncio.run(run("Change INC-1035 priority to High", model=model))[-1].turn
    assert result.tool_calls[0].status == "denied"
    assert result.diagnostics["route"] == "tickets"


def test_source_groups_are_applied_to_both_offered_and_executable_tools():
    orch = ChatOrchestrator(
        StructuredModel(), max_tool_rounds=4, tool_timeout_seconds=2
    )
    ctx = context()
    assert {t.name for t in orch.allowed_tools(ctx, "knowledge")} == {
        "search_knowledge"
    }
    assert "search_knowledge" not in {
        t.name for t in orch.allowed_tools(ctx, "tickets")
    }


def test_unknown_continuation_asks_which_list():
    result = asyncio.run(run("next page"))[-1].turn
    assert "Which ticket list" in result.content
    assert not result.tool_calls
