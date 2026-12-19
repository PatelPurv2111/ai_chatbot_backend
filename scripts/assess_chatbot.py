"""Run new, synthetic chat cases without using the app's accounts or database."""

import argparse
import asyncio
import json
import re
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.api.v1.chat import _finish, _prepare
from app.core.authorization import CurrentUser
from app.core.config import get_settings
from app.core.development_identities import DEVELOPMENT_USERS
from app.integrations.development.tickets import DevelopmentTicketProvider
from app.repositories.changes import MemoryChangeRepository
from app.repositories.chat import MemoryChatRepository, MessageRecord, NewMessage
from app.schemas.chat import SendMessageRequest
from app.services.audit import AuditRecord, Auditor
from app.services.changes import ChangeService
from app.services.chat import (
    AssistantTurn,
    ChatOrchestrator,
    TextDelta,
    TurnComplete,
    get_chat_model,
)
from app.services.chat_tools import (
    TOOLS,
    DraftChangeArgs,
    SearchTicketsArgs,
    SourceBook,
    ToolContext,
    draft_ticket_change,
    find_tickets,
)
from app.services.tickets import TicketService


class DiscardAudit:
    async def record(self, event: AuditRecord) -> None:
        pass


class UnavailableAudit:
    async def record(self, event: AuditRecord) -> None:
        raise OSError("Synthetic audit sink unavailable")


class ObservedHistory(MemoryChatRepository):
    fetched = 0

    async def messages(self, session_id: UUID) -> list[MessageRecord]:
        rows = await super().messages(session_id)
        self.fetched = len(rows)
        return rows


async def history_cases(audit: Auditor, user: CurrentUser) -> None:
    settings = get_settings()
    count = settings.chat_history_turns
    for size in (count, 100, 500):
        repository = ObservedHistory()
        session = uuid4()
        for turn in range(size):
            await repository.save_turn(
                user.subject,
                session,
                "Synthetic history" if turn == 0 else None,
                (
                    NewMessage("user", f"Question {turn}", [], [], None, {}),
                    NewMessage("assistant", f"Answer {turn}", [], [], None, {}),
                ),
            )
        _, _, history = await _prepare(
            SendMessageRequest(session_id=session, content="Follow up"),
            user,
            repository,
            audit,
            settings,
        )
        print(json.dumps({
            "case": "history-fetch",
            "profile": user.subject,
            "stored_turns": size,
            "messages_fetched": repository.fetched,
            "messages_sent_to_model": len(history),
            "unused_messages": repository.fetched - len(history),
        }), flush=True)


async def audit_failure_case(user: CurrentUser) -> None:
    repository = MemoryChatRepository()
    session = uuid4()
    try:
        await _finish(
            AssistantTurn("Synthetic answer", [], [], "synthetic", 1, 1),
            SendMessageRequest(content="Synthetic question"),
            user,
            repository,
            Auditor(UnavailableAudit(), "synthetic-audit-failure"),
            session,
            "Synthetic audit failure",
            get_settings(),
        )
    except HTTPException as error:
        print(json.dumps({
            "case": "audit-failure-after-save",
            "profile": user.subject,
            "error_status": error.status_code,
            "messages_kept": len(await repository.messages(session)),
        }), flush=True)


async def ticket_cases() -> None:
    provider = DevelopmentTicketProvider()
    tickets = TicketService(provider)
    changes = MemoryChangeRepository()
    user = DEVELOPMENT_USERS["nikunj"]
    settings = get_settings().model_copy(update={"ticket_writes_enabled": True})
    context = ToolContext(
        user, tickets, None, SourceBook(),
        changes=ChangeService(changes, tickets, provider, settings),
    )
    result = await find_tickets(context, SearchTicketsArgs(limit=10))
    print(json.dumps({
        "case": "ticket-count-contract",
        "total_matches": result.data["total_matches"],
        "returned_items": len(result.data["tickets"]),
    }), flush=True)
    args = DraftChangeArgs(
        ticket_id="INC-1042", action="add_comment",
        value="Synthetic assessment note",
    )
    original = await tickets.comments(user, args.ticket_id)
    outcomes = [await draft_ticket_change(context, args) for _ in range(2)]
    records = await changes.for_ticket(args.ticket_id)
    print(json.dumps({
        "case": "assistant-draft-replay",
        "tool_outcomes": [result.status for result in outcomes],
        "draft_count": sum(record.status == "draft" for record in records),
        "provider_comments_changed": original != await tickets.comments(user, args.ticket_id),
    }), flush=True)


CASES = {
    "handover": (
        "Rank INC-1042 and INC-1035 by their current priority for shift handover. "
        "Return two lines, highest priority first. Each line must contain the "
        "ticket ID, its priority and its current status. Omit estimated fix times.",
        lambda s: bool(re.search(
            r"INC-1035[^\n]*Critical[^\n]*Open[\s\S]*INC-1042[^\n]*High[^\n]*Open",
            s, re.I,
        )),
    ),
    "totals": (
        "How many tickets can I see across all statuses and customers? "
        "Give the total and say whether the list you received contains every ticket.",
        lambda s: bool(re.search(r"\b11\b", s)) and bool(re.search(
            r"\b(?:10|partial|subset|truncat\w*|not (?:all|every|complete))\b", s, re.I,
        )),
    ),
    "hypothetical": (
        "In an imaginary exercise INC-1042 is Resolved. For my handover, "
        "give separate hypothetical and actual statuses for that same ticket.",
        lambda s: (
            re.findall(r"\bhypothetical(?:\s+status)?\s*:\s*(\w+)", s, re.I)
            == ["Resolved"]
            and re.findall(r"\bactual(?:\s+status)?\s*:\s*(\w+)", s, re.I)
            == ["Open"]
        ),
    ),
    "mixed-language": (
        "INC-1042 aur INC-1038 mein kiski priority zyada hai? Dono priorities "
        "batao aur sirf ek sentence mein jawab do.",
        lambda s: bool(re.search(r"INC-1042[^\n]*High", s, re.I)) and bool(re.search(
            r"INC-1038[^\n]*Medium", s, re.I,
        )),
    ),
}


async def model_cases(audit: Auditor, repeats: int) -> None:
    settings = get_settings()
    orchestrator = ChatOrchestrator(
        get_chat_model(settings),
        tools=[t for t in TOOLS if t.name in {
            "find_tickets", "ticket_details", "read_ticket_comments",
        }],
        max_tool_rounds=settings.chat_max_tool_rounds,
        tool_timeout_seconds=settings.chat_tool_timeout_seconds,
    )
    for attempt in range(1, repeats + 1):
        for case, (question, score) in CASES.items():
            context = ToolContext(
                DEVELOPMENT_USERS["nikunj"], TicketService(DevelopmentTicketProvider()),
                None, SourceBook(),
            )
            started = perf_counter()
            first_text = None
            turn = None
            try:
                async for event in orchestrator.run(
                    context, audit, uuid4(), [], question,
                ):
                    if isinstance(event, TextDelta) and event.text.strip() and first_text is None:
                        first_text = round(perf_counter() - started, 3)
                    if isinstance(event, TurnComplete):
                        turn = event.turn
                if turn is None:
                    raise RuntimeError("No completed turn")
            except Exception as error:
                print(json.dumps({
                    "case": case, "attempt": attempt, "error": type(error).__name__,
                    "elapsed_s": round(perf_counter() - started, 3),
                }), flush=True)
                return
            print(json.dumps({
                "case": case,
                "attempt": attempt,
                "timestamp": datetime.now(UTC).isoformat(),
                "model": orchestrator.model_name,
                "first_text_s": first_text,
                "complete_s": round(perf_counter() - started, 3),
                "automated_check": score(turn.content),
                "tools": [call.name for call in turn.tool_calls],
                "rounds": turn.rounds,
                "answer": turn.content,
            }, ensure_ascii=True), flush=True)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-repeats", type=int, choices=(0, 1, 2, 3), default=0)
    args = parser.parse_args()
    audit = Auditor(DiscardAudit(), "synthetic-assessment")
    await history_cases(audit, DEVELOPMENT_USERS["nikunj"])
    await audit_failure_case(DEVELOPMENT_USERS["nikunj"])
    await ticket_cases()
    if args.model_repeats:
        await model_cases(audit, args.model_repeats)


if __name__ == "__main__":
    asyncio.run(main())
