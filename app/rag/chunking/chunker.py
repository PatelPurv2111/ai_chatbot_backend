"""Split parsed pages into overlapping chunks that remember page and section.

Chunks never span pages, so every chunk cites exactly one page. Splits prefer
paragraph, then sentence, then word boundaries.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.rag.parsers.pdf import ParsedPage

# "3 Diagnosis", "2.1 Check the uplink", "APPENDIX A" style headings.
HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+\S.{0,78}|[A-Z][A-Z0-9 &/-]{3,60})$")
MIN_CHUNK = 80


@dataclass(frozen=True, slots=True)
class Chunk:
    index: int
    page: int
    section: str | None
    text: str


def _is_heading(line: str) -> bool:
    if re.match(r"^(?:TCP|UDP|ESP|ICMP)(?:/|\b)", line, re.I):
        return False
    return bool(HEADING.match(line)) and not line.endswith((".", ",", ";", ":"))


def _pieces(text: str, size: int) -> Iterable[str]:
    """Yield units no longer than ``size``: paragraphs, sentences, then words."""
    for paragraph in re.split(r"\n\s*\n", text):
        rows = [line.strip() for line in paragraph.splitlines() if line.strip()]
        if len(rows) > 1 and all(row.startswith("|") for row in rows):
            header = (
                rows[0]
                if re.match(
                    r"^\|\s*(?:service|device|product|name)\s*\|", rows[0], re.I
                )
                else ""
            )
            for row in rows[1:] if header else rows:
                unit = f"{header} {row}" if header else row
                if len(unit) <= size:
                    yield unit
                else:
                    yield from _pieces(unit.strip("|"), size)
            continue
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        if len(paragraph) <= size:
            yield paragraph
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            if len(sentence) <= size:
                yield sentence
                continue
            words: list[str] = []
            for word in sentence.split():
                if words and len(" ".join([*words, word])) > size:
                    yield " ".join(words)
                    words = []
                words.append(word)
            if words:
                yield " ".join(words)


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    cut = text[-overlap:]
    space = cut.find(" ")
    return cut[space + 1 :] if space != -1 else cut


def chunk_pages(pages: list[ParsedPage], size: int, overlap: int) -> list[Chunk]:
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")

    chunks: list[Chunk] = []
    section: str | None = None

    for page in pages:
        # Track the latest heading line by line, splitting the page into blocks
        # that each belong to one section.
        blocks: list[tuple[str | None, list[str]]] = [(section, [])]
        for line in page.text.splitlines():
            stripped = line.strip()
            if stripped and _is_heading(stripped):
                section = stripped
                blocks.append((section, [stripped]))
            else:
                blocks[-1][1].append(line)

        # A title or heading with little text of its own is carried into the next
        # block instead of becoming a near-empty chunk.
        carry = ""
        for position, (block_section, lines) in enumerate(blocks):
            current = carry
            carry = ""
            for piece in _pieces("\n".join(lines), size):
                candidate = f"{current} {piece}".strip() if current else piece
                if len(candidate) <= size:
                    current = candidate
                    continue
                chunks.append(Chunk(len(chunks), page.number, block_section, current))
                carried = _tail(current, overlap)
                current = f"{carried} {piece}".strip() if carried else piece
                if len(current) > size:
                    current = piece
            if len(current) < MIN_CHUNK and position < len(blocks) - 1:
                carry = current
            elif current:
                chunks.append(Chunk(len(chunks), page.number, block_section, current))

    return chunks
