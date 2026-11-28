"""Text extraction from Excel spreadsheets (.xlsx), sheet by sheet."""

from pathlib import Path

import openpyxl

from app.rag.parsers.pdf import DocumentParseError, ParsedPage, _clean


def parse_xlsx(path: Path) -> list[ParsedPage]:
    """Parse an XLSX spreadsheet into ParsedPage instances.

    Each sheet is represented as a separate page, converting tabular data
    into clean pipe-delimited structured text with column headers preserved.
    """
    try:
        workbook = openpyxl.load_workbook(
            filename=str(path), read_only=True, data_only=True
        )
    except Exception as exc:
        raise DocumentParseError(
            f"XLSX could not be read: {type(exc).__name__}: {exc}"
        ) from exc

    pages: list[ParsedPage] = []

    try:
        for sheet_idx, sheet_name in enumerate(workbook.sheetnames, start=1):
            sheet = workbook[sheet_name]
            rows: list[str] = [f"Sheet: {sheet_name}"]
            for row in sheet.iter_rows(values_only=True):
                non_empty = [str(val).strip() for val in row if val is not None and str(val).strip()]
                if non_empty:
                    rows.append(" | ".join(non_empty))

            text = _clean("\n".join(rows))
            if len(rows) > 1:  # More than just the sheet title
                pages.append(ParsedPage(number=sheet_idx, text=text))
    finally:
        workbook.close()

    if not pages:
        raise DocumentParseError("XLSX contains no extractable data or rows")

    return pages
