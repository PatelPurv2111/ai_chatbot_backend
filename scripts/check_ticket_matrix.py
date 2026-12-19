"""Exercise ticket and workflow contracts using disposable, in-memory fixtures."""

import asyncio
import json
from collections import Counter
from dataclasses import replace
from uuid import uuid4

from app.core.config import get_settings
from app.core.roles import ROLES
from app.integrations.development.tickets import TICKETS, DevelopmentTicketProvider
from app.repositories.changes import MemoryChangeRepository
from app.schemas.changes import ChangeDraftIn
from app.schemas.tickets import TicketFilters
from app.services.audit import Auditor
from app.services.changes import ChangeService
from app.services.chat_tools import (
    DraftChangeArgs,
    SearchTicketsArgs,
    SourceBook,
    TicketArgs,
    ToolContext,
    draft_ticket_change,
    find_tickets,
    get_ticket,
    read_ticket_comments,
)
from app.services.notifications import NotificationHub
from app.services.tickets import TicketService
from scripts.assess_roles import profiles
from scripts.assess_chatbot import DiscardAudit, audit_failure_case, history_cases

# Independent expected permissions in Network, Security, Access order.
# 1 = read, 2 = comment, 3 = work, 4 = manage.
EXPECTED = {
    "managing_director": "444", "project_head": "414",
    "project_coordinator": "222", "noc_team_lead": "414",
    "soc_team_lead": "141", "regional_delivery_manager": "414",
    "support": "213", "junior_network_engineer": "311", "soc_analyst": "131",
    "it_ot_specialist": "313", "noc_intern": "311", "soc_intern": "131",
    "infra_intern": "313",
}
CATEGORIES = ("Network", "Security", "Access")


class Inbox:
    def __init__(self):
        self.events = []

    async def accept(self):
        pass

    async def send_json(self, payload):
        self.events.append(payload)


async def check():
    assert set(EXPECTED) == set(ROLES)
    users = profiles()
    # Give every role an identical scope for a second, controlled comparison.
    for role in ROLES:
        users["control-" + role] = replace(
            users["nikunj"], subject="control-" + role, roles=frozenset({role}),
        )
    provider = DevelopmentTicketProvider()
    tickets = TicketService(provider)
    settings = get_settings().model_copy(update={"ticket_writes_enabled": True})
    repository = MemoryChangeRepository()
    service = ChangeService(repository, tickets, provider, settings)
    author = replace(users["nikunj"], subject="fixture-author")
    hub = NotificationHub()
    inboxes = {key: Inbox() for key in users}
    for key, user in users.items():
        await hub.connect(inboxes[key], user)
    for ticket in TICKETS:
        value = "Low" if ticket.priority != "Low" else "Medium"
        draft, _ = await service.draft(
            author, ChangeDraftIn(ticket_id=ticket.id, action="set_priority",
                                  value=value, reason="Synthetic review"),
            idempotency_key=None,
        )
        pending = await service.confirm(author, draft.id)
        await hub.notify_pending_approval(pending)
        if ticket.status == "Resolved":
            await repository.create(replace(
                pending, id=uuid4(), action="set_status", value="Resolved",
                previous_value="Open", status="applied",
            ))
    counts = Counter()
    failures = []
    summary = {}
    for key, user in users.items():
        if not key.startswith("control-"):
            await history_cases(Auditor(DiscardAudit(), "history"), user)
            await audit_failure_case(user)
        role = next(iter(user.roles))
        visible = [t for t in TICKETS if t.site_id in user.site_ids
                   and t.customer_id in user.customer_ids]
        ids = {t.id for t in visible}
        levels = dict(zip(CATEGORIES, map(int, EXPECTED[role]), strict=True))
        context = ToolContext(user, tickets, None, SourceBook(), changes=service)

        def verify(kind, actual, expected, label=""):
            counts[kind] += 1
            if actual != expected:
                failures.append([key, kind, label, str(actual), str(expected)])

        pages = [await tickets.search(user, TicketFilters(), page, 3)
                 for page in range(1, (len(TICKETS) + 2) // 3 + 1)]
        verify("pages", [t.id for p in pages for t in p.items], [t.id for t in visible])
        for page in pages:
            verify("status_counts", page.status_counts, Counter(t.status for t in visible))
            verify("total", page.total, len(visible))
        for status in (None, "Open", "In progress", "Resolved"):
            for priority in (None, "Critical", "High", "Medium", "Low"):
                expected = [t.id for t in visible if (not status or t.status == status)
                            and (not priority or t.priority == priority)]
                result = await find_tickets(
                    context, SearchTicketsArgs(status=status, priority=priority, limit=10)
                )
                verify("filtered_search", (result.data["total_matches"], result.ticket_ids),
                       (len(expected), expected[:10]), f"{status}/{priority}")
        actionable = Counter()
        for t in TICKETS:
            args = TicketArgs(ticket_id=t.id)
            detail = await get_ticket(context, args)
            comments = await read_ticket_comments(context, args)
            verify("detail", detail.status, "ok" if t.id in ids else "not_found", t.id)
            verify("comments", comments.status, "ok" if t.id in ids else "not_found", t.id)
            if t.id in ids:
                verify("detail_fields", (detail.data["priority"], detail.data["status"]),
                       (t.priority, t.status), t.id)
                verify("comment_count", len(comments.data["comments"]),
                       len(await provider.comments(t.id)), t.id)
            for action, value, minimum in (
                ("add_comment", "Synthetic note", 2),
                ("set_status", "Resolved" if t.status != "Resolved" else "Open", 3),
                ("set_priority", "High" if t.priority != "High" else "Medium", 3),
            ):
                outcome = await draft_ticket_change(context, DraftChangeArgs(
                    ticket_id=t.id, action=action, value=value, reason="Synthetic review",
                ))
                allowed = t.id in ids and levels[t.category] >= minimum
                verify(action, outcome.status, "ok" if allowed else "error", t.id)
                if outcome.status == "ok":
                    actionable[action] += 1
        queue = await service.visible_to(user, only_open=True)
        others = [service.to_schema(user, row) for row in queue if row.created_by == author.subject]
        expected_approvals = {t.id for t in visible if levels[t.category] == 4}
        approvals = {row.ticket_id for row in others if row.can.approve}
        verify("approvals", approvals, expected_approvals)
        verify("rejections", {r.ticket_id for r in others if r.can.reject}, expected_approvals)
        alerts = [e["ticket_id"] for e in inboxes[key].events]
        verify("alerts", sorted(alerts),
               [] if role == "managing_director" else sorted(expected_approvals))
        dashboard = await service.visible_to(user, only_open=False)
        other_resolutions = [r for r in dashboard if r.status == "applied"
                             and r.created_by == author.subject]
        sample = next((t for t in visible if levels[t.category] >= 2), visible[0])
        args = DraftChangeArgs(ticket_id=sample.id, action="add_comment", value="Replay note")
        before = len(repository.rows)
        for _ in range(2):
            await draft_ticket_change(context, args)
        summary[key] = dict(
            ids=sorted(ids), notes=actionable["add_comment"], status=actionable["set_status"],
            priority=actionable["set_priority"], approvals=len(approvals),
            alerts=len(alerts), other_pending=len(others),
            other_resolutions=len(other_resolutions),
            visible_resolved=sum(t.status == "Resolved" for t in visible),
            replay_drafts=len(repository.rows) - before,
        )
    print(json.dumps(dict(checks=counts, failures=failures, profiles=summary)))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(check())
