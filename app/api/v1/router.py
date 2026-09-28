from fastapi import APIRouter

from app.api.v1 import chat, knowledge, tickets

router = APIRouter()
router.include_router(tickets.router)
router.include_router(knowledge.router)
router.include_router(chat.router)
