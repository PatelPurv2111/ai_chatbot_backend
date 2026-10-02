"""Ready-made rate-limit dependencies for the API.

The broad read limit is applied to whole routers in ``app/api/v1/router.py``; the
tighter limits on answering a question and on changing a ticket are applied to
those endpoints directly. Either way the limit is declared in the routing code
rather than hidden in middleware.

Limits are counted per authenticated user, so one noisy client cannot spend
another's allowance.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from app.core.auth import get_current_user
from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.rate_limit import Limit, RateLimiter, client_address

HOUR = 3600
MINUTE = 60


def get_rate_limiter(request: Request) -> RateLimiter:
    """The application-wide limiter, created once at startup."""
    return request.app.state.rate_limiter  # type: ignore[no-any-return]


Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Config = Annotated[Settings, Depends(get_settings)]
User = Annotated[CurrentUser, Depends(get_current_user)]


def per_user(
    name: str, limit_of: Callable[[Settings], Limit]
) -> Callable[..., Awaitable[None]]:
    """A dependency limiting ``name`` per authenticated user."""

    async def dependency(user: User, limiter: Limiter, settings: Config) -> None:
        await limiter.check(name, user.subject, limit_of(settings))

    return dependency


def per_address(
    name: str, limit_of: Callable[[Settings], Limit]
) -> Callable[..., Awaitable[None]]:
    """A dependency limiting ``name`` per client address, for unauthenticated routes."""

    async def dependency(request: Request, limiter: Limiter, settings: Config) -> None:
        await limiter.check(name, client_address(request), limit_of(settings))

    return dependency


chat_limit = per_user("chat", lambda s: Limit(s.rate_limit_chat_per_hour, HOUR))
change_limit = per_user("changes", lambda s: Limit(s.rate_limit_changes_per_hour, HOUR))
read_limit = per_user("reads", lambda s: Limit(s.rate_limit_reads_per_minute, MINUTE))
login_limit = per_address(
    "login", lambda s: Limit(s.rate_limit_login_per_minute, MINUTE)
)

ChatLimited = Depends(chat_limit)
ChangeLimited = Depends(change_limit)
ReadLimited = Depends(read_limit)
LoginLimited = Depends(login_limit)
