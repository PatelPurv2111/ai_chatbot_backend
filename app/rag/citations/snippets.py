"""Short, query-focused excerpts of a chunk for citation cards."""

from app.rag.embeddings.sparse import tokenize

SNIPPET_LENGTH = 320


def query_terms(query: str) -> list[str]:
    """Distinct query terms, longest first, for snippet focus and UI highlighting."""
    return sorted(set(tokenize(query)), key=lambda term: (-len(term), term))


def snippet(text: str, terms: list[str], length: int = SNIPPET_LENGTH) -> str:
    if len(text) <= length:
        return text
    lowered = text.lower()
    hits = [position for term in terms if (position := lowered.find(term)) != -1]
    center = min(hits) if hits else 0
    start = max(0, min(center - length // 3, len(text) - length))
    end = start + length
    # Snap to word boundaries so the excerpt does not start or end mid-word.
    if start > 0:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < start + 30 else start
    if end < len(text):
        space = text.rfind(" ", start, end)
        end = space if space > end - 30 else end
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end].strip()}{suffix}"
