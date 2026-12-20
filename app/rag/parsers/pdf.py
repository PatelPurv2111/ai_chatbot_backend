"""Text extraction from PDFs, page by page, so citations can name the page."""

import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError


class DocumentParseError(Exception):
    """The file could not be turned into text. The message is safe to store."""


@dataclass(frozen=True, slots=True)
class ParsedPage:
    number: int  # 1-based, as printed in citations
    text: str


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


PAGE_NUMBER = re.compile(r"^(page\s*)?\d+(\s*(of|/)\s*\d+)?$", re.IGNORECASE)


def _strip_running_lines(texts: list[str]) -> list[str]:
    """Drop page numbers and headers/footers repeated on most pages."""
    line_sets = [
        {line.strip() for line in text.splitlines() if line.strip()} for text in texts
    ]
    repeated: set[str] = set()
    if len(texts) >= 2:
        counts: dict[str, int] = {}
        for lines in line_sets:
            for line in lines:
                counts[line] = counts.get(line, 0) + 1
        repeated = {
            line for line, count in counts.items() if count >= max(2, 0.6 * len(texts))
        }
    return [
        "\n".join(
            line
            for line in text.splitlines()
            if line.strip() not in repeated and not PAGE_NUMBER.match(line.strip())
        )
        for text in texts
    ]


def _format_table(table: list[list[str | None]]) -> str:
    rows: list[str] = []
    for row in table:
        cells = [" ".join((cell or "").split()) for cell in row]
        if any(cells):
            rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def _extract_page_text(page: object) -> str:
    """Preserve table position and exclude its text from narrative extraction."""
    tables = page.find_tables()  # type: ignore[attr-defined]
    if not tables:
        return page.extract_text(x_tolerance=1) or ""  # type: ignore[attr-defined]
    blocks = []
    top = page.bbox[1]  # type: ignore[attr-defined]
    left, _, right, bottom = page.bbox  # type: ignore[attr-defined]
    for table in sorted(tables, key=lambda t: t.bbox[1]):
        if table.bbox[1] > top:
            region = page.crop((left, top, right, table.bbox[1]))  # type: ignore[attr-defined]
            blocks.append(region.extract_text(x_tolerance=1) or "")
        rows = table.extract(x_tolerance=1)
        # Only geometrically merged cells inherit a label; ordinary blanks stay blank.
        for r_index, row in enumerate(table.rows):
            for c_index, cell in enumerate(row.cells):
                if cell is not None or rows[r_index][c_index]:
                    continue
                for previous in range(r_index - 1, -1, -1):
                    parent = table.rows[previous].cells[c_index]
                    if parent is not None:
                        if parent[3] >= row.bbox[3] and rows[previous][c_index]:
                            rows[r_index][c_index] = rows[previous][c_index]
                        break
        blocks.append(_format_table(rows))
        top = max(top, table.bbox[3])
    if top < bottom:
        blocks.append(
            page.crop((left, top, right, bottom)).extract_text(x_tolerance=1) or ""  # type: ignore[attr-defined]
        )
    return "\n\n".join(block for block in blocks if block)


def parse_pdf(path: Path) -> list[ParsedPage]:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise DocumentParseError("PDF is encrypted")
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            raw = [_extract_page_text(page) for page in pdf.pages]
    except (PdfReadError, OSError, ValueError) as exc:
        raise DocumentParseError(
            f"PDF could not be read: {type(exc).__name__}"
        ) from exc

    pages = [
        ParsedPage(number=index + 1, text=_clean(text))
        for index, text in enumerate(_strip_running_lines(raw))
    ]

    if not any(page.text for page in pages):
        raise DocumentParseError(
            "PDF has no extractable text (it may be scanned; OCR is not enabled)"
        )
    return pages
