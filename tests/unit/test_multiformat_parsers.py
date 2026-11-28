from pathlib import Path

import openpyxl
import pytest
from docx import Document

from app.rag.parsers.docx import parse_docx
from app.rag.parsers.pdf import DocumentParseError
from app.rag.parsers.router import parse_document
from app.rag.parsers.xlsx import parse_xlsx


def create_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("1 DOCX Setup Guide", level=1)
    doc.add_paragraph("This is an installation procedure in Word format.")
    doc.add_paragraph("Step 1: Verify power supply.")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Interface"
    table.rows[0].cells[1].text = "Speed"
    table.rows[1].cells[0].text = "eth0"
    table.rows[1].cells[1].text = "10 Gbps"
    doc.save(str(path))
    return path


def create_sample_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Network Inventory"
    ws.append(["Hostname", "IP Address", "Role", "Status"])
    ws.append(["router-01", "10.0.0.1", "Core Gateway", "Active"])
    ws.append(["switch-02", "10.0.0.2", "Access Switch", "Backup"])
    wb.save(str(path))
    return path


def test_parse_docx_extracts_text_headings_and_tables(tmp_path: Path) -> None:
    docx_file = create_sample_docx(tmp_path / "guide.docx")
    pages = parse_docx(docx_file)

    assert len(pages) >= 1
    full_text = " ".join(p.text for p in pages)
    assert "1 DOCX Setup Guide" in full_text
    assert "installation procedure in Word format" in full_text
    assert "eth0 | 10 Gbps" in full_text


def test_parse_xlsx_extracts_sheets_and_rows(tmp_path: Path) -> None:
    xlsx_file = create_sample_xlsx(tmp_path / "inventory.xlsx")
    pages = parse_xlsx(xlsx_file)

    assert len(pages) == 1
    assert pages[0].number == 1
    assert "Sheet: Network Inventory" in pages[0].text
    assert "router-01 | 10.0.0.1 | Core Gateway | Active" in pages[0].text
    assert "switch-02 | 10.0.0.2 | Access Switch | Backup" in pages[0].text


def test_parse_document_router(tmp_path: Path) -> None:
    docx_file = create_sample_docx(tmp_path / "test.docx")
    xlsx_file = create_sample_xlsx(tmp_path / "test.xlsx")

    pages_docx = parse_document(docx_file)
    pages_xlsx = parse_document(xlsx_file)

    assert len(pages_docx) >= 1
    assert len(pages_xlsx) >= 1

    with pytest.raises(DocumentParseError, match="Unsupported file format"):
        parse_document(tmp_path / "test.unknown")
