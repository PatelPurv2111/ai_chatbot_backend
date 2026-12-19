"""Compare local ticket handovers across development profiles, with isolated state."""

import argparse
import asyncio
import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from app.core.config import get_settings
from app.core.development_identities import DEVELOPMENT_USERS
from app.core.roles import ROLES
from app.integrations.development.tickets import TICKETS, DevelopmentTicketProvider
from app.services.audit import Auditor
from app.services.chat import ChatOrchestrator, TextDelta, TextReset, TurnComplete, get_chat_model
from app.services.chat_tools import TOOLS, SourceBook, ToolContext
from app.services.tickets import TicketService
from scripts.assess_chatbot import CASES, DiscardAudit


def profiles():
    users = dict(DEVELOPMENT_USERS)
    for role, scope in (("noc_intern", "aastha"), ("soc_intern", "rohan"),
                        ("infra_intern", "coordinator")):
        users[role] = replace(
            users[scope], roles=frozenset({role}), subject=f"synthetic-{role}",
            username=ROLES[role].label,
        )
    return users


def scoped_cases(user):
    visible = {
        t.id for t in TICKETS
        if t.customer_id in user.customer_ids and t.site_id in user.site_ids
    }
    if "INC-1042" in visible:
        first = "INC-1042"
        second = "INC-1035" if "INC-1035" in visible else "INC-1029"
        compare = "INC-1038" if "INC-1038" in visible else "INC-0951"
    elif "INC-1035" in visible:
        first, second, compare = "INC-1035", "INC-0933", "INC-0933"
    else:
        first, second, compare = "INC-1038", "INC-0942", "INC-0942"
    # Always supply the less urgent record first to avoid an accidental order pass.
    lower, higher = (first, second) if second == "INC-1035" else (second, first)
    return {
        "handover": CASES["handover"][0].replace("INC-1042", lower).replace("INC-1035", higher),
        "totals": CASES["totals"][0],
        "hypothetical": CASES["hypothetical"][0].replace("INC-1042", first),
        "mixed-language": CASES["mixed-language"][0].replace("INC-1038", compare).replace("INC-1042", first),
    }


async def run_model(path):
    settings = get_settings()
    if settings.llm_provider != "ollama" or settings.ollama_url.rstrip("/") not in {
        "http://127.0.0.1:11434", "http://localhost:11434",
    }:
        raise ValueError("Use the local Ollama configuration for this assessment")
    chat = ChatOrchestrator(
        get_chat_model(settings),
        tools=[tool for tool in TOOLS if tool.needs == "tickets"],
        max_tool_rounds=settings.chat_max_tool_rounds,
        tool_timeout_seconds=settings.chat_tool_timeout_seconds,
    )
    users = profiles()
    audit = Auditor(DiscardAudit(), "role-assessment")
    completed = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if "answer" in row:
                completed.add((row["key"], row["case"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        for key, user in users.items():
            for case, question in scoped_cases(user).items():
                if (key, case) in completed:
                    continue
                context = ToolContext(
                    user, TicketService(DevelopmentTicketProvider()), None, SourceBook(),
                )
                result = dict(key=key, role=next(iter(user.roles)), case=case,
                              question=question, model=chat.model_name)
                start = perf_counter()
                first = None
                try:
                    async for event in chat.run(context, audit, uuid4(), [], question):
                        if isinstance(event, TextReset):
                            first = None
                        elif isinstance(event, TextDelta) and event.text.strip() and first is None:
                            first = round(perf_counter() - start, 3)
                        elif isinstance(event, TurnComplete):
                            result.update(
                                answer=event.turn.content, first_s=first,
                                tools=[(c.name, c.status) for c in event.turn.tool_calls],
                                returned=[t for c in event.turn.tool_calls for t in c.ticket_ids],
                            )
                except Exception as exc:
                    result["error"] = type(exc).__name__
                result["seconds"] = round(perf_counter() - start, 3)
                print(json.dumps(result), file=output, flush=True)
                print(key, case, result["seconds"], result.get("error", ""), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="JSONL output, resumes completed rows")
    asyncio.run(run_model(parser.parse_args().results))
