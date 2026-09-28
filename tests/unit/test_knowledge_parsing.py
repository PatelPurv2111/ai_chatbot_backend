from pathlib import Path

import pytest
from fpdf import FPDF

from app.rag.chunking.chunker import chunk_pages
from app.rag.citations.snippets import query_terms, snippet
from app.rag.embeddings.sparse import sparse_vector, tokenize
from app.rag.ingestion.manifest import ManifestError, read_manifest
from app.rag.parsers.pdf import DocumentParseError, ParsedPage, parse_pdf
from tests.knowledge_fixtures import SAMPLES

RUNBOOK = SAMPLES / "network" / "sample-network-troubleshooting-runbook.pdf"


def write_pdf(path: Path, pages: list[str]) -> Path:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=11)
    for text in pages:
        pdf.add_page()
        if text:
            pdf.multi_cell(0, 6, text)
    pdf.output(str(path))
    return path


def test_pdf_pages_keep_numbers_and_drop_running_headers() -> None:
    pages = parse_pdf(RUNBOOK)

    assert [page.number for page in pages] == [1, 2]
    assert "LNK-DOWN-17" in pages[1].text
    assert all("SAMPLE DOCUMENT" not in page.text for page in pages)
    assert all("Page 1" not in page.text for page in pages)


def test_pdf_without_text_is_rejected_as_possibly_scanned(tmp_path: Path) -> None:
    with pytest.raises(DocumentParseError, match="no extractable text"):
        parse_pdf(write_pdf(tmp_path / "blank.pdf", [""]))


def test_non_pdf_is_rejected(tmp_path: Path) -> None:
    fake = tmp_path / "fake.pdf"
    fake.write_text("not a pdf")

    with pytest.raises(DocumentParseError, match="could not be read"):
        parse_pdf(fake)


def test_chunks_track_page_and_section() -> None:
    chunks = chunk_pages(parse_pdf(RUNBOOK), size=900, overlap=150)
    diagnosis = next(chunk for chunk in chunks if "LNK-DOWN-17" in chunk.text)

    assert diagnosis.page == 2
    assert diagnosis.section == "3 Diagnosis"
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))


def test_long_text_is_split_with_overlap_and_size_limit() -> None:
    sentences = " ".join(f"Sentence number {n} about the uplink." for n in range(80))
    chunks = chunk_pages([ParsedPage(1, sentences)], size=300, overlap=60)

    assert len(chunks) > 5
    assert all(len(chunk.text) <= 300 for chunk in chunks)
    # Each chunk starts with the end of the previous one.
    assert chunks[1].text[:20] in chunks[0].text


def test_chunk_overlap_must_be_smaller_than_size() -> None:
    with pytest.raises(ValueError):
        chunk_pages([ParsedPage(1, "text")], size=100, overlap=100)


def test_sparse_vectors_index_error_codes_and_their_parts() -> None:
    assert {"lnk-down-17", "lnk", "down", "17"} <= set(tokenize("Alarm LNK-DOWN-17"))
    assert "the" not in tokenize("the uplink")
    vector = sparse_vector("uplink uplink gateway")
    assert len(vector.indices) == 2
    assert sorted(vector.indices) == vector.indices


def test_snippet_focuses_on_query_terms() -> None:
    text = (
        "Intro words. " * 60
        + "Error VPN-809 means the gateway is unreachable. "
        + "More. " * 60
    )
    excerpt = snippet(text, query_terms("what is vpn-809"))

    assert "VPN-809" in excerpt
    assert excerpt.startswith("…") and excerpt.endswith("…")
    assert len(excerpt) <= 330


def write_manifest(folder: Path, rows: list[str]) -> None:
    header = "file,title,customer_id,site_id,classification,owner"
    (folder / "manifest.csv").write_text("\n".join([header, *rows]), encoding="utf-8")


def test_manifest_reads_sub_folders_and_defaults_empty_site_to_all(
    tmp_path: Path,
) -> None:
    (tmp_path / "network").mkdir()
    write_pdf(tmp_path / "network" / "a.pdf", ["hello"])
    write_manifest(tmp_path, ["network/a.pdf,Doc A,customer-alpha,,internal,NOC"])

    [entry] = read_manifest(tmp_path)

    assert (entry.file, entry.site_id) == ("network/a.pdf", "*")


@pytest.mark.parametrize(
    ("row", "error"),
    [
        ("../secret.pdf,T,customer-alpha,,internal,", "inside the knowledge folder"),
        ("missing.pdf,T,customer-alpha,,internal,", "does not exist"),
        ("a.pdf,,customer-alpha,,internal,", "title is required"),
        ("a.pdf,T,customer-alpha,,top-secret,", "classification must be"),
        ("a.pdf,T,*,alpha-north,internal,", "needs a specific customer_id"),
        ("a.pdf,T,bad id!,,internal,", "customer_id must be"),
    ],
)
def test_manifest_rejects_invalid_rows(tmp_path: Path, row: str, error: str) -> None:
    write_pdf(tmp_path / "a.pdf", ["hello"])
    write_manifest(tmp_path, [row])

    with pytest.raises(ManifestError, match=error):
        read_manifest(tmp_path)


def test_sample_manifest_is_valid() -> None:
    assert len(read_manifest(SAMPLES)) == 6
