import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class Citation(BaseModel):
    document_id: uuid.UUID
    title: str
    version: int
    page: int
    section: str | None


class KnowledgeSearchResult(BaseModel):
    citation: Citation
    # Keep source text available internally, but never include it in API output.
    snippet: str = Field(exclude=True)
    score: float
    classification: str
    text: str = Field(default="", exclude=True)
    dense_similarity: float | None = Field(default=None, exclude=True)


class KnowledgeSearchResponse(BaseModel):
    query: str
    # Query terms for highlighting matches in snippets.
    terms: list[str]
    results: list[KnowledgeSearchResult]


class KnowledgeDocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    file_name: str
    version: int
    status: str
    classification: str
    customer_id: str
    site_id: str
    owner: str | None
    page_count: int
    chunk_count: int
    updated_at: datetime
    error: str | None


class KnowledgeDocumentList(BaseModel):
    items: list[KnowledgeDocumentOut]
