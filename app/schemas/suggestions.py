from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field

from app.schemas.knowledge import KnowledgeSearchResult
from app.schemas.tickets import SimilarIncident


def _collapse(value: object) -> object:
    return " ".join(value.split()) if isinstance(value, str) else value


class SuggestionRequest(BaseModel):
    # What the person has typed so far. Short fragments match too loosely to help.
    text: Annotated[
        str, BeforeValidator(_collapse), Field(min_length=12, max_length=2000)
    ]


class SuggestionResponse(BaseModel):
    text: str
    # Words to highlight in article snippets.
    terms: list[str]
    # Past tickets like this problem: resolved ones carry the fix, open ones mean
    # it is already reported.
    tickets: list[SimilarIncident]
    # Best passage per document, never two from the same one.
    articles: list[KnowledgeSearchResult]
    # False until the similar-incidents index has been built at least once.
    indexed: bool
    # Sources that failed; the rest are still returned.
    unavailable: list[Literal["tickets", "articles"]]
