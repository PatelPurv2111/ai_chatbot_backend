"""What a ticket "means" for similarity, and why two tickets are alike.

Explanations are computed here from the tickets themselves, never by the language
model, so they are fast, repeatable and cannot be invented.
"""

import hashlib
import re
from collections.abc import Sequence
from typing import Literal

from app.rag.embeddings.sparse import tokenize
from app.schemas.tickets import Ticket, TicketComment

Confidence = Literal["high", "medium", "low"]

# Error and rule codes such as LNK-DOWN-17, AUTH-BRUTE-01, VPN-809 or UPL-N1.
CODE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]+)+\b")
# Ticket numbers look like codes but are identifiers, not symptoms.
TICKET_NUMBER = re.compile(r"^(?:INC|SR|REQ|RITM|CHG|PRB)-\d+$")
# Words too generic to count as "shared terms" in an explanation.
GENERIC = frozenset(
    {
        "site",
        "user",
        "users",
        "ticket",
        "issue",
        "request",
        "alert",
        "north",
        "west",
        "central",
        "was",
        "were",
        "then",
        "after",
        "every",
        "percent",
        "minutes",
        "new",
    }
)
MAX_SHARED_TERMS = 4


def ticket_text(ticket: Ticket, comments: Sequence[TicketComment] = ()) -> str:
    """The text embedded for a ticket: symptoms and outcome, not people or dates."""
    notes = " ".join(comment.body for comment in comments)
    return " ".join(
        part
        for part in (ticket.subject, ticket.category, ticket.summary, notes)
        if part
    )


def fingerprint(text: str) -> str:
    """Changes whenever the embedded text changes, so re-indexing can skip the rest."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def codes(text: str) -> set[str]:
    return {code for code in CODE.findall(text) if not TICKET_NUMBER.match(code)}


def _terms(text: str) -> set[str]:
    return {
        token
        for token in tokenize(text)
        if len(token) > 3 and not token.isdigit() and token not in GENERIC
    }


def _shared(source_text: str, other_text: str) -> tuple[list[str], list[str]]:
    """Codes and distinctive terms found in both texts."""
    shared_codes = sorted(codes(source_text) & codes(other_text))
    lowered_codes = {code.lower() for code in shared_codes}
    shared_terms = sorted(
        (_terms(source_text) & _terms(other_text)) - lowered_codes,
        key=lambda term: (-len(term), term),
    )[:MAX_SHARED_TERMS]
    return shared_codes, shared_terms


def explain(
    source: Ticket, source_text: str, other: Ticket, other_text: str
) -> list[str]:
    """Plain-language reasons the two tickets are related, strongest first."""
    reasons = []
    shared_codes, shared_terms = _shared(source_text, other_text)
    if shared_codes:
        reasons.append(f"Same code: {', '.join(shared_codes)}")
    if source.category == other.category:
        reasons.append(f"Same category: {source.category}")
    if source.site_id == other.site_id:
        reasons.append(f"Same site: {source.site_id}")
    if shared_terms:
        reasons.append(f"Shared terms: {', '.join(shared_terms)}")
    return reasons


def explain_draft(draft: str, other_text: str) -> list[str]:
    """Reasons a ticket matches text someone is still typing. A draft has no
    category or site yet, so only codes and terms count."""
    shared_codes, shared_terms = _shared(draft, other_text)
    reasons = []
    if shared_codes:
        reasons.append(f"Same code: {', '.join(shared_codes)}")
    if shared_terms:
        reasons.append(f"Shared terms: {', '.join(shared_terms)}")
    return reasons


def confidence(score: float, high: float, medium: float) -> Confidence:
    if score >= high:
        return "high"
    if score >= medium:
        return "medium"
    return "low"
