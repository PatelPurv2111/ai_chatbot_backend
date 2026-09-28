from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.roles import KNOWLEDGE_READ_ROLES
from app.schemas.knowledge import KnowledgeDocumentList, KnowledgeSearchResponse
from app.services.audit import Auditor, get_auditor
from app.services.knowledge import KnowledgeService, get_knowledge_service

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
