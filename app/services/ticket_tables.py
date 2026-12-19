"""Render record projections without model-written IDs or classification."""

from collections.abc import Sequence
from typing import Any

HEADERS = {
    "id": "Ticket number",
    "category": "Category",
    "status": "Status",
    "priority": "Priority",
    "subject": "Subject",
}


def cell(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\n", " ")
        .replace("\r", " ")
    )


def render_ticket_table(
    data: dict[str, Any],
    fields: Sequence[str],
    classify_by: str | None = None,
    count_only: bool = False,
) -> str:
    total, page, size = data["total_matches"], data["page"], data["page_size"]
    rows = data["tickets"]
    if count_only:
        return f"There are {total} matching tickets within your access."
    if not rows:
        return (
            f"No more tickets on page {page}; there are {total} matching tickets "
            "within your access."
            if total
            else "No matching tickets were found within your access."
        )
    if classify_by:
        rows = sorted(rows, key=lambda row: (row[classify_by], row["id"]))
    lines = [
        "| " + " | ".join(HEADERS[f] for f in fields) + " |",
        "| " + " | ".join("---" for _ in fields) + " |",
    ]
    lines.extend("| " + " | ".join(cell(row[f]) for f in fields) + " |" for row in rows)
    first = (page - 1) * size + 1
    footer = f"Showing {first}–{first + len(rows) - 1} of {total} matching tickets."
    if data["has_more"]:
        footer += ' Ask "next page" to continue.'
    if classify_by:
        footer += f" Classified by {classify_by} on this page."
    return "\n".join(lines) + "\n\n" + footer
