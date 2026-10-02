from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.roles import TICKET_READ_ROLES
from app.schemas.suggestions import SuggestionRequest, SuggestionResponse
from app.services.audit import Auditor, get_auditor
from app.services.suggestions import SuggestionService, get_suggestion_service

router = APIRouter(prefix="/suggestions", tags=["suggestions"])

Reader = Annotated[CurrentUser, Depends(require_roles(*TICKET_READ_ROLES))]
Service = Annotated[SuggestionService, Depends(get_suggestion_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]

LIMIT = 3


@router.post("", response_model=SuggestionResponse)
async def suggest(
    body: SuggestionRequest, user: Reader, service: Service, audit: Audit
) -> SuggestionResponse:
    """Past tickets and articles matching a problem as it is being described, so
    it can often be solved without raising a ticket."""
    response = await service.suggest(user, body.text, LIMIT)
    await audit.record(
        "ticket.suggest",
        user,
        resource_type="ticket",
        payload={
            "text": response.text,
            "tickets": [item.ticket.id for item in response.tickets],
            "articles": [
                {
                    "document_id": str(result.citation.document_id),
                    "page": result.citation.page,
                }
                for result in response.articles
            ],
            "unavailable": response.unavailable,
        },
    )
    return response
