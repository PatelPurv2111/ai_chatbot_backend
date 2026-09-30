import time
from collections.abc import Callable
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core import auth

ISSUER = "https://idp.example.test/realms/test"
AUDIENCE = "ai-assistant-api"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

TICKETS = "/api/v1/tickets"


class StaticJwksClient:
    class _Key:
        key = PRIVATE_KEY.public_key()

    def get_signing_key_from_jwt(self, token: str) -> Any:
        jwt.get_unverified_header(token)
        return self._Key()


def make_token(key: Any = PRIVATE_KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-123",
        "iat": now,
        "exp": now + 300,
        "roles": ["support"],
        "customer_ids": ["customer-bravo"],
        "site_ids": ["bravo-central"],
    }
    claims.update(overrides)
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def oidc(use_settings: Callable[..., object], monkeypatch: pytest.MonkeyPatch) -> None:
    use_settings(app_env="production", oidc_issuer=ISSUER, oidc_audience=AUDIENCE)
    monkeypatch.setattr(auth, "get_jwks_client", lambda *_: StaticJwksClient())


def test_request_without_credentials_is_rejected(client: TestClient) -> None:
    response = client.get(TICKETS)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_unknown_development_user_is_rejected(client: TestClient) -> None:
    response = client.get(TICKETS, headers={"X-Development-User": "mallory"})

    assert response.status_code == 401


def test_development_header_is_ignored_outside_development(
    client: TestClient, use_settings: Callable[..., object]
) -> None:
    use_settings(app_env="production")
    response = client.get(TICKETS, headers={"X-Development-User": "nikunj"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Bearer token required"


def test_bearer_token_requires_oidc_configuration(
    client: TestClient, use_settings: Callable[..., object]
) -> None:
    use_settings(app_env="production")
    response = client.get(TICKETS, headers=bearer(make_token()))

    assert response.status_code == 503


@pytest.mark.usefixtures("oidc")
def test_valid_token_is_accepted_and_tenant_scoped(client: TestClient) -> None:
    from app.integrations.development.tickets import DevelopmentTicketProvider
    from app.main import app
    from app.services.tickets import get_ticket_provider

    # The development provider is blocked in production; allow it for this test.
    app.dependency_overrides[get_ticket_provider] = DevelopmentTicketProvider
    response = client.get(TICKETS, headers=bearer(make_token()))

    assert response.status_code == 200
    # Current ticket first, then the tenant's resolved history.
    assert [item["id"] for item in response.json()["items"]] == [
        "INC-1035",
        "INC-0975",
        "INC-0933",
    ]


@pytest.mark.usefixtures("oidc")
@pytest.mark.parametrize(
    ("description", "token"),
    [
        ("garbage", "not-a-jwt"),
        ("wrong signing key", make_token(key=OTHER_KEY)),
        ("expired", make_token(exp=int(time.time()) - 60)),
        ("wrong audience", make_token(aud="another-api")),
        ("wrong issuer", make_token(iss="https://evil.example.test")),
        ("missing subject", make_token(sub=None)),
        ("missing expiry", make_token(exp=None)),
    ],
)
def test_invalid_token_is_rejected(
    client: TestClient, description: str, token: str
) -> None:
    response = client.get(TICKETS, headers=bearer(token))

    assert response.status_code == 401, description


@pytest.mark.usefixtures("oidc")
def test_token_without_ticket_role_is_forbidden(client: TestClient) -> None:
    response = client.get(TICKETS, headers=bearer(make_token(roles=["guest"])))

    assert response.status_code == 403
    assert response.json()["detail"] == "Insufficient role"


def test_unsafe_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "bad id\nvalue"})

    assert response.headers["X-Request-ID"] != "bad id\nvalue"
