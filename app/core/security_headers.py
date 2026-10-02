"""Security response headers.

The API serves JSON, not pages, so the policy is deliberately strict: nothing is
allowed to load or frame anything. The two exceptions are the OpenAPI docs, which
pull Swagger UI from a CDN, and the knowledge PDF preview, which the frontend
opens in an object element.

HSTS is sent only when the request arrived over HTTPS, so local HTTP development
is unaffected and a browser is never pinned to HTTPS for localhost.
"""

from collections.abc import Awaitable, Callable

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

# An API response should never execute, frame, or be framed.
API_CSP = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
# Swagger UI and ReDoc load their own script, styles and fonts from jsdelivr.
DOCS_CSP = (
    "default-src 'none'; "
    "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "img-src 'self' https://fastapi.tiangolo.com data:; "
    "font-src 'self' https://cdn.jsdelivr.net; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "frame-ancestors 'none'; base-uri 'none'"
)
DOCS_PATHS = ("/docs", "/redoc", "/docs/oauth2-redirect")

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # This API needs none of these device features.
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), interest-cohort=()"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-site",
    # Ticket and knowledge content must never be cached by a shared proxy.
    "Cache-Control": "no-store",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Callable[..., Awaitable[None]], hsts_seconds: int) -> None:
        super().__init__(app)
        self._hsts = f"max-age={hsts_seconds}; includeSubDomains"

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in BASE_HEADERS.items():
            response.headers.setdefault(name, value)
        path = request.url.path
        response.headers.setdefault(
            "Content-Security-Policy",
            DOCS_CSP if path in DOCS_PATHS else API_CSP,
        )
        # Only meaningful over TLS, and only honoured there.
        if request.url.scheme == "https":
            response.headers.setdefault("Strict-Transport-Security", self._hsts)
        return response
