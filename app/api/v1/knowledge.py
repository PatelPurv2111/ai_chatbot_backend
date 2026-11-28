import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.roles import KNOWLEDGE_READ_ROLES
from app.schemas.knowledge import KnowledgeDocumentList, KnowledgeSearchResponse
from app.services.audit import Auditor, get_auditor
from app.services.knowledge import (
    DocumentChanged,
    DocumentNotAvailable,
    KnowledgeService,
    get_knowledge_service,
)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

KnowledgeReader = Annotated[CurrentUser, Depends(require_roles(*KNOWLEDGE_READ_ROLES))]
Service = Annotated[KnowledgeService, Depends(get_knowledge_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]


@router.get("/search", response_model=KnowledgeSearchResponse)
async def search_knowledge(
    user: KnowledgeReader,
    service: Service,
    audit: Audit,
    q: Annotated[str, Query(min_length=2, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
) -> KnowledgeSearchResponse:
    query = " ".join(q.split())
    response = await service.search(user, query, limit)
    await audit.record(
        "knowledge.search",
        user,
        resource_type="knowledge",
        payload={
            "query": query,
            "limit": limit,
            "results": [
                {
                    "document_id": str(result.citation.document_id),
                    "page": result.citation.page,
                }
                for result in response.results
            ],
        },
    )
    return response


@router.get("/documents", response_model=KnowledgeDocumentList)
async def list_documents(
    user: KnowledgeReader, service: Service, audit: Audit
) -> KnowledgeDocumentList:
    items = await service.documents(user)
    await audit.record(
        "knowledge.documents.list",
        user,
        resource_type="knowledge",
        payload={"count": len(items)},
    )
    return KnowledgeDocumentList(items=items)


@router.get(
    "/documents/{document_id}/file",
    response_class=FileResponse,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def document_file(
    document_id: uuid.UUID,
    user: KnowledgeReader,
    service: Service,
    audit: Audit,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    """The indexed PDF, for source previews. Same access rules as search."""
    try:
        record, path = await service.document_file(
            user, document_id, settings.knowledge_base_dir
        )
    except DocumentNotAvailable:
        await audit.record(
            "knowledge.document.view",
            user,
            outcome="denied",
            resource_type="knowledge_document",
            resource_id=str(document_id),
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found") from None
    except DocumentChanged:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This document changed after it was indexed. Re-run the knowledge import.",
        ) from None
    await audit.record(
        "knowledge.document.view",
        user,
        resource_type="knowledge_document",
        resource_id=str(record.id),
        customer_id=record.customer_id,
        site_id=record.site_id,
        payload={"title": record.title, "version": record.version},
    )
    return FileResponse(
        path,
        media_type="application/pdf",
        content_disposition_type="inline",
        filename=path.name,
        # Restricted documents must not linger in shared caches.
        headers={"Cache-Control": "private, no-store"},
    )
