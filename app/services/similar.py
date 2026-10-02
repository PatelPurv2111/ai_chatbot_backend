"""Similar incidents: index ticket text and suggest related, accessible tickets."""

from collections.abc import Callable
from dataclasses import dataclass

import structlog
from fastapi import Depends

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.domain.tickets.provider import TicketProvider
from app.rag.embeddings.dense import Embedder
from app.rag.retrieval.store import get_qdrant_client
from app.repositories.similar import (
    SimilarFeedbackRepository,
    SqlSimilarFeedbackRepository,
)
from app.schemas.tickets import SimilarIncident, SimilarIncidentList, Ticket
from app.services.knowledge import get_embedder
from app.services.tickets import (
    TicketNotAccessible,
    TicketService,
    get_ticket_provider,
)
from app.similarity.store import TicketHit, TicketVectorStore
from app.similarity.text import (
    confidence,
    explain,
    explain_draft,
    fingerprint,
    ticket_text,
)

logger = structlog.get_logger()


class SimilarUnavailable(Exception):
    """Qdrant or the embedding model failed. Details are logged, never returned."""


@dataclass(frozen=True, slots=True)
class IndexReport:
    indexed: int
    unchanged: int
    removed: int


@dataclass(frozen=True, slots=True)
class Thresholds:
    minimum: float
    medium: float
    high: float


class SimilarIncidentService:
    def __init__(
        self,
        store: TicketVectorStore,
        embedder: Embedder,
        provider: TicketProvider,
        thresholds: Thresholds,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._provider = provider
        self._tickets = TicketService(provider)
        self._thresholds = thresholds

    async def _text(self, ticket: Ticket) -> str:
        return ticket_text(ticket, await self._provider.comments(ticket.id))

    async def index(self) -> IndexReport:
        """Embed every ticket whose text changed since the last run."""
        tickets = list(await self._provider.all())
        texts = {ticket.id: await self._text(ticket) for ticket in tickets}
        known = await self._store.fingerprints()
        changed = [t for t in tickets if known.get(t.id) != fingerprint(texts[t.id])]
        removed = set(known) - {ticket.id for ticket in tickets}
        if changed:
            vectors = await self._embedder.embed([texts[t.id] for t in changed])
            await self._store.ensure_collection(len(vectors[0]))
            await self._store.upsert(
                [
                    (ticket, vector, fingerprint(texts[ticket.id]))
                    for ticket, vector in zip(changed, vectors, strict=True)
                ]
            )
        await self._store.remove(removed)
        return IndexReport(len(changed), len(tickets) - len(changed), len(removed))

    async def similar(
        self, user: CurrentUser, ticket_id: str, limit: int
    ) -> SimilarIncidentList:
        """Related tickets the user may see. Raises ``TicketNotAccessible``."""
        source = await self._tickets.get(user, ticket_id)
        source_text = await self._text(source)
        try:
            indexed = await self._store.exists()
            vector = await self._store.vector(source.id)
            if vector is None:  # not indexed yet (e.g. a brand-new ticket)
                [vector] = await self._embedder.embed([source_text])
            hits = await self._store.search(
                vector, user, source.id, limit * 2, self._thresholds.minimum
            )
        except Exception as exc:
            raise SimilarUnavailable(f"{type(exc).__name__}: {exc}") from exc

        items = await self._items(
            user, hits, lambda other, text: explain(source, source_text, other, text)
        )
        return SimilarIncidentList(
            ticket_id=source.id, items=items[:limit], indexed=indexed
        )

    async def similar_to_text(
        self, user: CurrentUser, text: str, vector: list[float], limit: int
    ) -> tuple[list[SimilarIncident], bool]:
        """Tickets like a problem still being described, and whether the index
        exists. ``vector`` is the embedding of ``text``, computed by the caller."""
        try:
            indexed = await self._store.exists()
            hits = await self._store.search(
                vector, user, None, limit * 2, self._thresholds.minimum
            )
        except Exception as exc:
            raise SimilarUnavailable(f"{type(exc).__name__}: {exc}") from exc
        items = await self._items(
            user, hits, lambda _other, other_text: explain_draft(text, other_text)
        )
        return items[:limit], indexed

    async def _items(
        self,
        user: CurrentUser,
        hits: list[TicketHit],
        reasons: Callable[[Ticket, str], list[str]],
    ) -> list[SimilarIncident]:
        items = []
        for hit in hits:
            try:
                # Re-check access and load fresh data: the index is never trusted alone.
                other = await self._tickets.get(user, hit.ticket_id)
            except TicketNotAccessible:
                continue
            items.append(
                SimilarIncident(
                    ticket=other,
                    score=round(hit.score, 3),
                    confidence=confidence(
                        hit.score, self._thresholds.high, self._thresholds.medium
                    ),
                    reasons=reasons(other, await self._text(other)),
                )
            )
        # Resolved incidents first among equals: they carry the fix.
        items.sort(key=lambda item: (-item.score, item.ticket.status != "Resolved"))
        return items


def thresholds_from(settings: Settings) -> Thresholds:
    return Thresholds(
        settings.similar_min_score,
        settings.similar_medium_score,
        settings.similar_high_score,
    )


def get_similar_store(settings: Settings = Depends(get_settings)) -> TicketVectorStore:
    return TicketVectorStore(
        get_qdrant_client(settings.qdrant_url), settings.similar_collection
    )


def get_similar_service(
    store: TicketVectorStore = Depends(get_similar_store),
    embedder: Embedder = Depends(get_embedder),
    provider: TicketProvider = Depends(get_ticket_provider),
    settings: Settings = Depends(get_settings),
) -> SimilarIncidentService:
    return SimilarIncidentService(store, embedder, provider, thresholds_from(settings))


def get_similar_feedback_repository(
    settings: Settings = Depends(get_settings),
) -> SimilarFeedbackRepository:
    return SqlSimilarFeedbackRepository(settings.database_url)


async def build_similar_index(settings: Settings) -> IndexReport | None:
    """Refresh the index from the configured ticket provider; logs, never raises."""
    try:
        service = SimilarIncidentService(
            get_similar_store(settings),
            get_embedder(settings),
            get_ticket_provider(settings),
            thresholds_from(settings),
        )
        report = await service.index()
    except Exception as exc:
        logger.error("similar_index_failed", error=f"{type(exc).__name__}: {exc}")
        return None
    logger.info(
        "similar_index_ready",
        indexed=report.indexed,
        unchanged=report.unchanged,
        removed=report.removed,
    )
    return report
