from fastapi import APIRouter

from app.api.v1 import changes, chat, development, knowledge, me, tickets

router = APIRouter()
router.include_router(tickets.router)
router.include_router(changes.router)
router.include_router(knowledge.router)
router.include_router(chat.router)
router.include_router(me.router)
router.include_router(development.router)
