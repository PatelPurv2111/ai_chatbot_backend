from fastapi import APIRouter

from app.api.v1 import (
    auth,
    changes,
    chat,
    development,
    knowledge,
    me,
    notifications,
    suggestions,
    tickets,
    users,
)
from app.core.limits import LoginLimited, ReadLimited

# Every authenticated router carries the broad per-user read limit. The expensive
# paths (answering a question, changing a ticket) add a tighter one of their own.
reads = [ReadLimited]

router = APIRouter()
router.include_router(tickets.router, dependencies=reads)
router.include_router(changes.router, dependencies=reads)
router.include_router(knowledge.router, dependencies=reads)
router.include_router(suggestions.router, dependencies=reads)
router.include_router(chat.router, dependencies=reads)
router.include_router(me.router, dependencies=reads)
router.include_router(users.router, dependencies=reads)
# Signing in is unauthenticated, so each auth route carries its own limit.
router.include_router(auth.router)
router.include_router(notifications.router)
# Unauthenticated: limited per client address instead.
router.include_router(development.router, dependencies=[LoginLimited])
