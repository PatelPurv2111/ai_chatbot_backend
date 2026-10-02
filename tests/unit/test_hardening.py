"""Phase 12: security headers and rate limits."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core import rate_limit as rate_limit_module
from app.core.rate_limit import Limit, MemoryCounter, RateLimiter
from app.core.security_headers import API_CSP, DOCS_CSP
from app.main import app


def as_user(name: str) -> dict[str, str]:
    return {"X-Development-User": name}


# Any fixed instant: it only has to stay still for the length of a test.
FROZEN = 1_770_000_000.0


def steady(enabled: bool = True) -> RateLimiter:
    """A limiter with a pinned clock, so its window cannot roll over mid-test."""
    # Port 1 is never listening, so this also exercises the in-process fallback.
    return RateLimiter("redis://127.0.0.1:1/0", enabled, clock=lambda: FROZEN)


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the window.

    Limits count into a fixed bucket, ``floor(now / window)``. Without this a run
    that straddles a bucket boundary starts counting again half way through a
    test, which is correct behaviour but makes the test flake.
    """
    monkeypatch.setattr(rate_limit_module.time, "time", lambda: 1_770_000_000.0)


@pytest.fixture
def limiter(client: TestClient) -> Iterator[RateLimiter]:
    """A limiter with no Redis behind it, so it counts in process."""
    limiter = steady()
    previous = app.state.rate_limiter
    app.state.rate_limiter = limiter
    yield limiter
    app.state.rate_limiter = previous


# --- Security headers --------------------------------------------------------------


def test_api_responses_carry_the_security_headers(client: TestClient) -> None:
    response = client.get("/api/v1/tickets", headers=as_user("kuldeep"))

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Content-Security-Policy"] == API_CSP
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "camera=()" in response.headers["Permissions-Policy"]


def test_errors_carry_the_headers_too(client: TestClient) -> None:
    # A refusal must not be served with weaker headers than a success.
    response = client.get("/api/v1/tickets")

    assert response.status_code == 401
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Content-Security-Policy"] == API_CSP


def test_the_docs_get_a_policy_that_lets_swagger_load(client: TestClient) -> None:
    response = client.get("/docs")

    assert response.status_code == 200
    assert response.headers["Content-Security-Policy"] == DOCS_CSP
    assert "cdn.jsdelivr.net" in response.headers["Content-Security-Policy"]


def test_hsts_is_not_sent_over_plain_http(client: TestClient) -> None:
    # Pinning a browser to HTTPS for a local HTTP address would break development.
    response = client.get("/health/live")

    assert "Strict-Transport-Security" not in response.headers


def test_hsts_is_sent_over_https(client: TestClient) -> None:
    response = client.get("https://testserver/health/live")

    assert response.headers["Strict-Transport-Security"].startswith("max-age=")
    assert "includeSubDomains" in response.headers["Strict-Transport-Security"]


# --- Rate limits -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_limit_allows_its_quota_then_refuses() -> None:
    limiter = steady()
    limit = Limit(requests=3, window_seconds=60)

    for _ in range(3):
        await limiter.check("test", "user-a", limit)

    with pytest.raises(Exception) as caught:
        await limiter.check("test", "user-a", limit)
    assert caught.value.status_code == 429  # type: ignore[attr-defined]
    assert "Retry-After" in caught.value.headers  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_one_users_traffic_does_not_spend_anothers() -> None:
    limiter = steady()
    limit = Limit(requests=2, window_seconds=60)

    await limiter.check("test", "user-a", limit)
    await limiter.check("test", "user-a", limit)
    # user-b starts with a full allowance.
    await limiter.check("test", "user-b", limit)


@pytest.mark.asyncio
async def test_limits_can_be_switched_off() -> None:
    limiter = steady(enabled=False)

    for _ in range(50):
        await limiter.check("test", "user-a", Limit(requests=1, window_seconds=60))


@pytest.mark.asyncio
async def test_an_unreachable_store_still_counts_in_process() -> None:
    # Redis being down must not remove the limit, nor refuse honest requests.
    limiter = steady()
    limit = Limit(requests=1, window_seconds=60)

    await limiter.check("test", "user-a", limit)

    with pytest.raises(Exception) as caught:
        await limiter.check("test", "user-a", limit)
    assert caught.value.status_code == 429  # type: ignore[attr-defined]


def test_the_counter_forgets_the_previous_window() -> None:
    counter = MemoryCounter()

    assert counter.incr("k", bucket=1) == 1
    assert counter.incr("k", bucket=1) == 2
    # A new window starts the count again.
    assert counter.incr("k", bucket=2) == 1


def test_the_limit_description_reads_plainly() -> None:
    assert Limit(60, 3600).description == "60 per 1 h"
    assert Limit(120, 60).description == "120 per 1 min"
    assert Limit(5, 30).description == "5 per 30 s"


def test_reads_are_limited_per_user(
    client: TestClient, limiter: RateLimiter, use_settings
) -> None:
    use_settings(rate_limit_enabled=True, rate_limit_reads_per_minute=3)

    codes = [
        client.get("/api/v1/tickets", headers=as_user("kuldeep")).status_code
        for _ in range(4)
    ]

    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429


def test_a_refused_request_says_when_to_try_again(
    client: TestClient, limiter: RateLimiter, use_settings
) -> None:
    use_settings(rate_limit_enabled=True, rate_limit_reads_per_minute=1)
    client.get("/api/v1/tickets", headers=as_user("kuldeep"))

    refused = client.get("/api/v1/tickets", headers=as_user("kuldeep"))

    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0
    assert "Too many requests" in refused.json()["detail"]


def test_one_users_reads_do_not_block_another(
    client: TestClient, limiter: RateLimiter, use_settings
) -> None:
    use_settings(rate_limit_enabled=True, rate_limit_reads_per_minute=1)
    client.get("/api/v1/tickets", headers=as_user("kuldeep"))

    assert client.get("/api/v1/tickets", headers=as_user("kuldeep")).status_code == 429
    # Nikunj has spent none of his own allowance.
    assert client.get("/api/v1/tickets", headers=as_user("nikunj")).status_code == 200


def test_signing_in_is_limited_per_address(
    client: TestClient, limiter: RateLimiter, use_settings
) -> None:
    # Unauthenticated, so it cannot be counted per user.
    use_settings(rate_limit_enabled=True, rate_limit_login_per_minute=2)

    codes = [
        client.get("/api/v1/auth/development-identities").status_code for _ in range(3)
    ]

    assert codes[:2] == [200, 200]
    assert codes[2] == 429


def test_health_and_metrics_are_never_rate_limited(
    client: TestClient, limiter: RateLimiter, use_settings
) -> None:
    # Monitoring must keep working while a user is being throttled.
    use_settings(rate_limit_enabled=True, rate_limit_reads_per_minute=1)

    for _ in range(5):
        assert client.get("/health/live").status_code == 200
        assert client.get("/metrics").status_code == 200
