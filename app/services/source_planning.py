"""Choose the data source and validated operation before generating an answer."""

import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from app.domain.chat.model import ChatModel, ChatModelError, ModelMessage
from app.services.grounding import (
    ClassificationField,
    PlannedTicketFilters,
    Route,
    TicketField,
    TicketOperation,
    structured,
)
from app.services.user_context import account_intent, normalize_operation_state

TICKET = re.compile(r"\b(?:INC|SR|REQ|RITM|CHG|PRB)-(?:[A-Z0-9]+-)*\d{1,8}\b", re.I)
TICKET_NOUN = re.compile(r"\b(tickets?|incidents?)\b", re.I)
DOCUMENT = re.compile(
    r"\b(documents?|documentation|runbooks?|guides?|polic(?:y|ies)|procedures?|pdf)\b",
    re.I,
)
LIST = re.compile(
    r"\b(list|show|display|find|search|give|get|count|classify|group|categorize|categorise)\b",
    re.I,
)
CLASSIFY = re.compile(
    r"\b(classify|classification|group|categorize|categorise)\b", re.I
)
SMALLTALK = re.compile(
    r"(?:hi|hello|hey|thanks|thank you|good morning|good afternoon|good evening)[!. ]*",
    re.I,
)
BASIS_QUESTION = (
    "On what basis would you like me to classify the tickets—"
    "category, status or priority?"
)


def basis(text: str) -> ClassificationField | None:
    match = re.search(r"\b(category|categories|status|priority)\b", text, re.I)
    values: dict[str, ClassificationField] = {
        "category": "category",
        "categories": "category",
        "status": "status",
        "priority": "priority",
    }
    return values.get(match[1].lower()) if match else None


def finalize(plan: Route) -> Route:
    if plan.account_target == "other":
        return plan.model_copy(
            update={
                "route": "account_context",
                "account_fields": [],
                "query": "Other account question",
                "clarification": "",
            }
        )
    if plan.route == "account_context":
        plan = plan.model_copy(
            update={
                "query": "Signed-in account question",
                "clarification": "",
                "account_fields": plan.account_fields or ["username", "email", "roles"],
            }
        )
    if plan.route == "knowledge" and plan.operation != "answer":
        return plan.model_copy(
            update={
                "route": "clarify",
                "clarification": (
                    "Do you want document information or current ticket records?"
                ),
            }
        )
    if plan.route in {"tickets", "mixed"} and plan.operation == "answer":
        return plan.model_copy(
            update={
                "route": "clarify",
                "clarification": (
                    "Would you like to list tickets, read a ticket, read comments "
                    "or request a change?"
                ),
            }
        )
    if plan.route == "mixed" and plan.operation == "draft":
        return plan.model_copy(
            update={
                "route": "clarify",
                "clarification": (
                    "Should I check the documented guidance first, or draft "
                    "the ticket change?"
                ),
            }
        )
    if plan.route in {"tickets", "mixed"} and plan.operation in {"list", "count"}:
        fields = list(dict.fromkeys(["id", *plan.fields]))
        if plan.classification_requested and plan.classify_by is None:
            return plan.model_copy(
                update={"route": "clarify", "clarification": BASIS_QUESTION}
            )
        if plan.classify_by and plan.classify_by not in fields:
            fields.append(plan.classify_by)
        plan = plan.model_copy(update={"fields": fields, "page_size": 50})
    if (
        plan.route in {"tickets", "mixed"}
        and plan.operation in {"details", "comments", "similar"}
        and not plan.ticket_id
    ):
        return plan.model_copy(
            update={
                "route": "clarify",
                "clarification": "Which ticket number should I check?",
            }
        )
    return plan


def listing(question: str) -> Route:
    classify = bool(CLASSIFY.search(question))
    classify_by = basis(question) if classify else None
    status = next(
        (
            v
            for v in ["In progress", "Resolved", "Open"]
            if re.search(r"\b" + v + r"\b", question, re.I)
        ),
        None,
    )
    priority = next(
        (
            v
            for v in ["Critical", "High", "Medium", "Low"]
            if re.search(r"\b" + v + r"\b", question, re.I)
        ),
        None,
    )
    only_ids = bool(
        re.search(
            r"\bonly\b.*\b(numbers?|ids?|tickets?)\b|\b(numbers?|ids?)\s+only\b|"
            r"\bticket\s+(?:numbers?|ids?)\b",
            question,
            re.I,
        )
    )
    fields: list[TicketField] = (
        ["id"] if only_ids else ["id", "status", "priority", "category"]
    )
    query = None
    match = re.search(
        r"\b(?:list|show|find|search|display|get)\s+(.*?)\s+(?:tickets?|incidents?)\b",
        question,
        re.I,
    )
    if match:
        words = re.sub(r"\bin progress\b", "", match[1], flags=re.I).split()
        remaining = [
            w
            for w in words
            if w.lower()
            not in {
                "all",
                "the",
                "my",
                "our",
                "these",
                "those",
                "open",
                "resolved",
                "critical",
                "high",
                "medium",
                "low",
                "of",
                "me",
                "available",
            }
        ]
        query = " ".join(remaining) or None
    after = re.search(
        r"\b(?:about|matching|containing|related to)\s+([\w.-]+)", question, re.I
    )
    if after:
        query = after[1]
    return finalize(
        Route(
            route="tickets",
            query=question[:300],
            clarification="",
            operation="count" if re.search(r"\bcount\b", question, re.I) else "list",
            ticket_filters=PlannedTicketFilters(
                query=query, status=status, priority=priority
            ),
            fields=fields,
            classification_requested=classify,
            classify_by=classify_by,
        )
    )


async def choose_route(
    model: ChatModel,
    question: str,
    history: Sequence[ModelMessage],
    prior_sources: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    operation_state: dict[str, Any] | None = None,
    tool_catalog: list[dict[str, str]] | None = None,
) -> Route:
    text = question.strip()
    intent = account_intent(text)
    if intent is not None:
        if not intent.remainder:
            return Route(
                route="account_context",
                query="Account question",
                clarification="",
                account_fields=intent.fields,
                account_target=intent.target,
            )
        remaining_plan = await choose_route(
            model,
            intent.remainder,
            history,
            prior_sources,
            diagnostics,
            operation_state,
            tool_catalog,
        )
        return remaining_plan.model_copy(update={"account_fields": intent.fields})
    if SMALLTALK.fullmatch(text):
        return Route(route="conversation", query=text[:300], clarification="")
    previous = None
    if operation_state:
        try:
            previous = Route.model_validate(normalize_operation_state(operation_state))
        except ValidationError:
            pass
    next_page = bool(
        re.fullmatch(
            r"(?:show\s+)?(?:the\s+)?(?:next page|more tickets|continue)[.!? ]*",
            text,
            re.I,
        )
    )
    short_basis = re.fullmatch(
        r"(?:(?:by|on|according to|based on)\s+)?(?:their\s+)?"
        r"(category|categories|status|priority)[.!? ]*",
        text,
        re.I,
    )
    if previous and previous.operation in {"list", "count"}:
        if short_basis:
            return finalize(
                previous.model_copy(
                    update={
                        "route": "tickets",
                        "clarification": "",
                        "classify_by": basis(text),
                        "classification_requested": True,
                        "page": 1,
                    }
                )
            )
        if next_page:
            if previous.route == "clarify":
                return finalize(previous.model_copy(update={"route": "tickets"}))
            return finalize(
                previous.model_copy(
                    update={"route": "tickets", "page": previous.page + 1}
                )
            )
    if next_page:
        return Route(
            route="clarify",
            query=text[:300],
            clarification="Which ticket list would you like to continue?",
        )
    ticket = TICKET.search(question)
    change_request = re.search(
        r"^(?:please\s+)?(?:change|update|set|add|post|draft|assign|close|resolve|delete)\b|"
        r"\b(?:can|could|would|will) you (?:please )?"
        r"(?:change|update|set|add|post|draft|assign|close|resolve|delete)\b",
        text,
        re.I,
    )
    if ticket and change_request:
        return Route(
            route="tickets",
            operation="draft",
            query=question[:300],
            clarification="",
            ticket_id=ticket[0].upper(),
        )
    if (
        TICKET_NOUN.search(question)
        and LIST.search(question)
        and not DOCUMENT.search(question)
        and not ticket
        and not re.search(
            r"\b(how|why|instructions?|recommended|configure|troubleshoot\w*)\b",
            question,
            re.I,
        )
    ):
        if not re.search(r"\b(not|except|excluding|either)\b", question, re.I):
            return listing(question)
    if (
        ticket
        and not DOCUMENT.search(question)
        and not re.search(
            r"\b(ports?|protocols?|configuration|configure|error|"
            r"troubleshoot\w*|how to)\b",
            question,
            re.I,
        )
    ):
        operation: TicketOperation = (
            "comments"
            if re.search(r"\bcomments?|notes\b", question, re.I)
            else "details"
        )
        if re.search(r"\b(similar|seen.*before)\b", question, re.I):
            operation = "similar"
        return Route(
            route="tickets",
            operation=operation,
            query=question[:300],
            clarification="",
            ticket_id=ticket[0].upper(),
        )
    referential = bool(
        re.search(r"\b(?:its|it|same|previous)\b", text, re.I)
        or re.match(r"^(?:and\b|what about\b)", text, re.I)
        or re.search(
            r"\b(?:this|that|these|those)\s+(?:one|ones|ticket|incident|policy|"
            r"procedure|document|guide|rule|setting|value|threshold|timeout|"
            r"interface|device)\b",
            text,
            re.I,
        )
    )
    if DOCUMENT.search(question) and not re.search(r"\b(?:its|it)\b", text, re.I):
        referential = False
    if referential and not history:
        return Route(
            route="clarify",
            query=text[:300],
            clarification="Which product, document or ticket are you referring to?",
        )
    if (
        not referential
        and not TICKET_NOUN.search(question)
        and (
            DOCUMENT.search(question)
            or (
                not TICKET_NOUN.search(question)
                and re.search(
                    r"\b(ports?|protocols?|configuration|configure|error|troubleshoot\w*|thresholds?)\b",
                    question,
                    re.I,
                )
            )
        )
        and not ticket
    ):
        return Route(route="knowledge", query=text[:300], clarification="")
    try:
        plan = await structured(
            model,
            Route,
            "Plan sources and tool operations. Do not answer. tickets means current "
            "service-desk records, knowledge means approved document facts, mixed "
            "requires both. conversation is non-factual conversation. clarify is "
            "missing source, subject or required arguments. A policy ABOUT tickets "
            "comes from documents; a list OF tickets comes from records. Output "
            "format (table, only numbers) never determines the source. For list/count "
            "supply ticket_filters, fields and pagination, not an instructional "
            "sentence as the keyword query. Never assume a classification basis: "
            "set classification_requested=true and classify_by=null when the user "
            "asks to classify without specifying category/status/priority. Preserve "
            "technical identifiers. Resolve true references using history; explicit "
            "current intent wins over history. Choose an operation supported by "
            "the available tools. No missing source may be silently replaced with "
            "another source.\n"
            "account_context is an LLM answer from authenticated account context, "
            "not a tool. It supports only the signed-in user's username, email and "
            "assigned roles. Set account_fields to the fields requested, and "
            "account_target=other for someone else's account information. For "
            "account plus tickets/documents select the latter route, include "
            "account_fields, and query only the non-account part. Role permissions "
            "and policies come from documents. Do not put account values into "
            "the search query. No account lookup tool exists.\n"
            + json.dumps(
                {
                    "question": question,
                    "history": [
                        {"role": m.role, "content": m.content} for m in history
                    ],
                    "prior_sources": prior_sources,
                    "previous_plan": operation_state,
                    "available_tools": tool_catalog or [],
                }
            ),
            "routing",
            diagnostics,
        )
        identifiers = {
            x.upper()
            for x in re.findall(r"\b[A-Z]+(?:-[A-Z0-9]+)*-\d+\b", question, re.I)
        }
        preserved = plan.query + " " + (plan.ticket_id or "")
        if not identifiers.issubset(
            {
                x.upper()
                for x in re.findall(r"\b[A-Z]+(?:-[A-Z0-9]+)*-\d+\b", preserved, re.I)
            }
        ):
            raise ChatModelError("Planner discarded identifiers")
        if plan.operation in {"list", "count"} and CLASSIFY.search(question):
            plan = plan.model_copy(update={"classification_requested": True})
        return finalize(plan)
    except ChatModelError:
        return Route(
            route="clarify",
            query=text[:300],
            clarification=(
                "Do you want current ticket records or information from the "
                "approved documents?"
            ),
        )
