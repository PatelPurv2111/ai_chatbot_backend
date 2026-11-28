"""The import manifest: which PDFs to ingest and who may read each one.

``manifest.csv`` sits in the knowledge folder, one row per PDF. ``file`` is the
path relative to that folder (sub-folders such as ``network/`` are allowed)::

    file,title,customer_id,site_id,classification,owner
    network/runbook.pdf,Network Runbook,customer-alpha,alpha-north,internal,NOC

``customer_id`` ``*`` means every customer; an empty ``site_id`` (or ``*``) means
every site of that customer. Every row is validated before anything is imported.
"""

import csv
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.roles import CLASSIFICATIONS
from app.rag.retrieval.access import ANY

MANIFEST_NAME = "manifest.csv"
REQUIRED_COLUMNS = (
    "file",
    "title",
    "customer_id",
    "site_id",
    "classification",
    "owner",
)
SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,255}$")


ALLOWED_EXTENSIONS = (".pdf", ".docx", ".xlsx")


class ManifestError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    file: str
    title: str
    customer_id: str
    site_id: str
    classification: str
    owner: str | None


def read_manifest(folder: Path) -> list[ManifestEntry]:
    path = folder / MANIFEST_NAME
    if not path.is_file():
        raise ManifestError(f"{MANIFEST_NAME} not found in {folder}")

    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ManifestError(
                f"{MANIFEST_NAME} is missing columns: {', '.join(missing)}"
            )
        rows = list(reader)

    errors: list[str] = []
    entries: list[ManifestEntry] = []
    seen: set[str] = set()
    for line, row in enumerate(rows, start=2):
        values = {key: (row.get(key) or "").strip() for key in REQUIRED_COLUMNS}
        file = values["file"].replace("\\", "/")
        relative = PurePosixPath(file)
        problems = []
        if (
            not any(file.lower().endswith(ext) for ext in ALLOWED_EXTENSIONS)
            or relative.is_absolute()
            or ".." in relative.parts
            or ":" in file
        ):
            problems.append(
                f"file must be a supported document path ({', '.join(ALLOWED_EXTENSIONS)}) inside the knowledge folder"
            )
        elif not (folder / relative).is_file():
            problems.append(f"{file} does not exist")
        if file in seen:
            problems.append(f"{file} is listed twice")
        if not values["title"]:
            problems.append("title is required")
        if values["customer_id"] != ANY and not SAFE_ID.match(values["customer_id"]):
            problems.append("customer_id must be an ID or *")
        site = values["site_id"] or ANY
        if site != ANY and not SAFE_ID.match(site):
            problems.append("site_id must be an ID, * or empty")
        if values["customer_id"] == ANY and site != ANY:
            problems.append("a site needs a specific customer_id")
        if values["classification"] not in CLASSIFICATIONS:
            problems.append(
                f"classification must be one of {', '.join(CLASSIFICATIONS)}"
            )
        if problems:
            errors.extend(f"line {line}: {problem}" for problem in problems)
            continue
        seen.add(file)
        entries.append(
            ManifestEntry(
                file=file,
                title=values["title"][:255],
                customer_id=values["customer_id"],
                site_id=site,
                classification=values["classification"],
                owner=values["owner"] or None,
            )
        )

    if errors:
        raise ManifestError(f"{MANIFEST_NAME} has errors:\n  " + "\n  ".join(errors))
    return entries
