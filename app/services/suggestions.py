"""Answers before a ticket exists: past tickets and articles that match a problem
while it is still being described."""

import asyncio

import structlog
from fastapi import Depends

from app.core.authorization import CurrentUser
from app.core.roles import KNOWLEDGE_READ_ROLES
from app.rag.citations.snippets import query_terms
from app.rag.embeddings.dense import Embedder
from app.schemas.knowledge import KnowledgeSearchResult
from app.schemas.suggestions import SuggestionResponse
from app.schemas.tickets import SimilarIncident
from app.services.knowledge import (
    KnowledgeService,
    KnowledgeUnavailable,
    get_embedder,
    get_knowledge_service,
)
from app.services.similar import (
    SimilarIncidentService,
    SimilarUnavailable,
    get_similar_service,
)

logger = structlog.get_logger()


class SuggestionService:
    def __init__(
        self,
        embedder: Embedder,
        similar: SimilarIncidentService,
        knowledge: KnowledgeService,
    ) -> None:
        self._embedder = embedder
        self._similar = similar
        self._knowledge = knowledge

    async def suggest(
        self, user: CurrentUser, text: str, limit: int
    ) -> SuggestionResponse:
        """Never raises for a failing source: it is listed in ``unavailable``."""
        response = SuggestionResponse(
            text=text,
            terms=query_terms(text),
            tickets=[],
            articles=[],
            indexed=False,
            unavailable=[],
        )
        try:
            # One embedding serves both searches; it is the expensive part.
            [vector] = await self._embedder.embed([text])
        except Exception as exc:
            logger.error("suggestions_failed", error=f"{type(exc).__name__}: {exc}")
            response.unavailable = ["tickets", "articles"]
            return response

        tickets, articles = await asyncio.gather(
            self._tickets(user, text, vector, limit),
            self._articles(user, text, vector, limit),
        )
        if tickets is None:
            response.unavailable.append("tickets")
        else:
            response.tickets, response.indexed = tickets
        if articles is None:
            response.unavailable.append("articles")
        else:
            response.articles = articles
        return response

    async def _tickets(
        self, user: CurrentUser, text: str, vector: list[float], limit: int
    ) -> tuple[list[SimilarIncident], bool] | None:
        try:
            return await self._similar.similar_to_text(user, text, vector, limit)
        except SimilarUnavailable as exc:
            logger.error("similar_search_failed", error=str(exc))
            return None

    async def _articles(
        self, user: CurrentUser, text: str, vector: list[float], limit: int
    ) -> list[KnowledgeSearchResult] | None:
        if not user.roles.intersection(KNOWLEDGE_READ_ROLES):
            return []
        try:
            # Several passages often come from one document; ask for more, keep one.
            found = await self._knowledge.search(user, text, limit * 3, dense=vector)
        except KnowledgeUnavailable as exc:
            logger.error("knowledge_search_failed", error=str(exc))
            return None
        best: dict[str, KnowledgeSearchResult] = {}
        for result in found.results:
            best.setdefault(str(result.citation.document_id), result)
        return list(best.values())[:limit]


def get_suggestion_service(
    embedder: Embedder = Depends(get_embedder),
    similar: SimilarIncidentService = Depends(get_similar_service),
    knowledge: KnowledgeService = Depends(get_knowledge_service),
) -> SuggestionService:
    return SuggestionService(embedder, similar, knowledge)
