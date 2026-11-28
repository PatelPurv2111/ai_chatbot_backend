"""Unified multi-format document parser dispatching by file extension."""

from pathlib import Path

from app.rag.parsers.docx import parse_docx
from app.rag.parsers.pdf import DocumentParseError, ParsedPage, parse_pdf
from app.rag.parsers.xlsx import parse_xlsx

SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".xlsx"})


def parse_document(path: Path) -> list[ParsedPage]:
    """Parse a document into structured pages based on its extension."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return parse_pdf(path)
    elif suffix == ".docx":
        return parse_docx(path)
    elif suffix == ".xlsx":
        return parse_xlsx(path)
    else:
        raise DocumentParseError(
            f"Unsupported file format '{suffix}'. Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
