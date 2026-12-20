"""Text extraction from Word (.docx) documents, section by section."""

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.rag.parsers.pdf import DocumentParseError, ParsedPage, _clean


def parse_docx(path: Path) -> list[ParsedPage]:
    """Parse a DOCX file into ParsedPage instances.

    Each major heading or page break marks a section/page boundary.
    Tables are converted to markdown/structured text to preserve layout.
    """
    try:
        doc = Document(path)
    except Exception as exc:
        raise DocumentParseError(
            f"DOCX could not be read: {type(exc).__name__}: {exc}"
        ) from exc

    pages: list[ParsedPage] = []
    current_lines: list[str] = []

    def flush_page() -> None:
        text = _clean("\n".join(current_lines))
        if text:
            pages.append(ParsedPage(number=len(pages) + 1, text=text))
        current_lines.clear()

    for child in doc.element.body:
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            text_clean = p.text.strip()

            # Check for page breaks
            has_page_break = any(
                node.get(qn("w:type")) == "page" for node in p._p.iter(qn("w:br"))
            ) or bool(p.paragraph_format.page_break_before)
            if has_page_break and current_lines:
                flush_page()

            if text_clean:
                current_lines.append(text_clean)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            table_lines: list[str] = []
            for row in tbl.rows:
                cells = [" ".join(c.text.split()) for c in row.cells]
                if any(cells):
                    table_lines.append(" | ".join(cells))
            if table_lines:
                current_lines.append("\n" + "\n".join(table_lines) + "\n")

    flush_page()

    if not pages:
        raise DocumentParseError("DOCX contains no extractable text")

    return pages
