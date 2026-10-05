import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.auth import TOKEN_ALGORITHM, TOKEN_ISSUER
from app.core.config import DEVELOPMENT_SIGNING_KEY
from app.domain.users.model import UserRecord
from app.repositories.users import MemoryUserRepository
from tests.conftest import TEST_PASSWORD, bearer, sign_in

TICKETS = "/api/v1/tickets"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/me"


@pytest.fixture
def kuldeep(make_account: Callable[..., UserRecord]) -> UserRecord:
    return make_account(
        "kuldeep@company.test",
        "noc_team_lead",
        name="Kuldeep",
        sites=("alpha-north", "alpha-west"),
    )


def login(client: TestClient, email: str, password: str) -> Any:
    return client.post(LOGIN, json={"email": email, "password": password})


def forged_token(user: UserRecord, **over: Any) -> str:
    key = over.pop("key", DEVELOPMENT_SIGNING_KEY)
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_ISSUER,
        "sub": str(user.id),
        "iat": now,
        "exp": now + 300,
        "ver": user.token_version,
    }
    claims.update(over)
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm=TOKEN_ALGORITHM)


# --- Without credentials ----------------------------------------------------------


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


# --- Signing in -------------------------------------------------------------------


def test_signing_in_returns_a_token_that_opens_the_api(
    client: TestClient, kuldeep: UserRecord
) -> None:
    response = login(client, "kuldeep@company.test", TEST_PASSWORD)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["roles"] == ["noc_team_lead"]
    assert body["user"]["auth_mode"] == "password"
    tickets = client.get(TICKETS, headers=bearer(body["access_token"]))
    assert tickets.status_code == 200
    assert {item["id"] for item in tickets.json()["items"]} >= {"INC-1042"}


def test_email_is_not_case_sensitive(client: TestClient, kuldeep: UserRecord) -> None:
    response = login(client, "  Kuldeep@Company.TEST ", TEST_PASSWORD)

    assert response.status_code == 200


def test_wrong_password_and_unknown_email_get_the_same_answer(
    client: TestClient, kuldeep: UserRecord
) -> None:
    wrong_password = login(client, "kuldeep@company.test", "not the password")
    unknown_email = login(client, "nobody@company.test", TEST_PASSWORD)

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_repeated_wrong_passwords_lock_the_account(
    client: TestClient, kuldeep: UserRecord
) -> None:
    for _ in range(5):
        assert login(client, "kuldeep@company.test", "guess").status_code == 401

    # Locked: even the right password is refused until the lock expires.
    response = login(client, "kuldeep@company.test", TEST_PASSWORD)

    assert response.status_code == 423
    assert "locked" in response.json()["detail"]


def test_a_successful_sign_in_resets_the_failure_count(
    client: TestClient, kuldeep: UserRecord, user_repository: MemoryUserRepository
) -> None:
    for _ in range(4):
        login(client, "kuldeep@company.test", "guess")
    assert login(client, "kuldeep@company.test", TEST_PASSWORD).status_code == 200

    assert user_repository.rows[kuldeep.id].failed_logins == 0
    assert user_repository.rows[kuldeep.id].last_login_at is not None


def test_a_disabled_account_cannot_sign_in(
    client: TestClient, kuldeep: UserRecord, user_repository: MemoryUserRepository
) -> None:
    token = sign_in(client, "kuldeep@company.test")
    rows = user_repository.rows
    rows[kuldeep.id] = replace(rows[kuldeep.id], is_active=False)

    assert login(client, "kuldeep@company.test", TEST_PASSWORD).status_code == 403
    # A token issued before it was disabled stops working too.
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_sign_in_is_audited(
    client: TestClient, kuldeep: UserRecord, audit_log: Any
) -> None:
    login(client, "kuldeep@company.test", "guess")
    sign_in(client, "kuldeep@company.test")

    events = [(e.event_type, e.outcome, e.actor_id) for e in audit_log.events]
    assert events == [
        ("auth.login", "denied", str(kuldeep.id)),
        ("auth.login", "success", str(kuldeep.id)),
    ]
    # The password never reaches the audit trail.
    assert TEST_PASSWORD not in str(audit_log.events)


def test_sign_in_needs_a_signing_key_outside_development(
    client: TestClient, kuldeep: UserRecord, use_settings: Callable[..., object]
) -> None:
    use_settings(app_env="production")

    response = login(client, "kuldeep@company.test", TEST_PASSWORD)

    assert response.status_code == 503
    assert response.json()["detail"] == "Sign-in is not configured"


def test_a_short_signing_key_is_refused(
    client: TestClient, kuldeep: UserRecord, use_settings: Callable[..., object]
) -> None:
    use_settings(app_env="production", auth_secret_key="too-short")

    assert login(client, "kuldeep@company.test", TEST_PASSWORD).status_code == 503


# --- Tokens -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("description", "overrides"),
    [
        ("wrong signing key", {"key": "another-key-that-is-long-enough-to-use"}),
        ("expired", {"exp": int(time.time()) - 60}),
        ("wrong audience", {"aud": "another-api"}),
        ("wrong issuer", {"iss": "https://evil.example.test"}),
        ("missing subject", {"sub": None}),
        ("missing version", {"ver": None}),
        ("old version", {"ver": -1}),
        ("subject not an account", {"sub": "dev-nikunj"}),
    ],
)
def test_invalid_token_is_rejected(
    client: TestClient,
    kuldeep: UserRecord,
    description: str,
    overrides: dict[str, Any],
) -> None:
    token = forged_token(kuldeep, **overrides)

    assert client.get(TICKETS, headers=bearer(token)).status_code == 401, description


def test_garbage_token_is_rejected(client: TestClient, user_repository: Any) -> None:
    assert client.get(TICKETS, headers=bearer("not-a-jwt")).status_code == 401


def test_signing_out_ends_every_session(
    client: TestClient, kuldeep: UserRecord
) -> None:
    first = sign_in(client, "kuldeep@company.test")
    second = sign_in(client, "kuldeep@company.test")

    assert client.post("/api/v1/auth/logout", headers=bearer(first)).status_code == 204

    assert client.get(ME, headers=bearer(first)).status_code == 401
    assert client.get(ME, headers=bearer(second)).status_code == 401


def test_a_role_change_applies_to_the_next_request(
    client: TestClient, kuldeep: UserRecord, user_repository: MemoryUserRepository
) -> None:
    token = sign_in(client, "kuldeep@company.test")
    rows = user_repository.rows
    rows[kuldeep.id] = replace(rows[kuldeep.id], role="soc_team_lead")

    me = client.get(ME, headers=bearer(token)).json()

    assert me["roles"] == ["soc_team_lead"]
    assert me["ticket_access"]["Network"] == "read"


# --- Changing your own password ---------------------------------------------------


def test_changing_password_needs_the_current_one(
    client: TestClient, kuldeep: UserRecord
) -> None:
    token = sign_in(client, "kuldeep@company.test")

    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": "wrong", "new_password": "a brand new secret"},
        headers=bearer(token),
    )

    assert response.status_code == 422


def test_changing_password_ends_other_sessions(
    client: TestClient, kuldeep: UserRecord
) -> None:
    old = sign_in(client, "kuldeep@company.test")

    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "a brand new secret"},
        headers=bearer(old),
    )

    assert response.status_code == 200, response.text
    assert client.get(ME, headers=bearer(old)).status_code == 401
    new = response.json()["access_token"]
    assert client.get(ME, headers=bearer(new)).status_code == 200
    assert (
        login(client, "kuldeep@company.test", "a brand new secret").status_code == 200
    )


def test_a_weak_new_password_is_refused(
    client: TestClient, kuldeep: UserRecord
) -> None:
    token = sign_in(client, "kuldeep@company.test")

    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "short"},
        headers=bearer(token),
    )

    assert response.status_code == 422
    assert "at least" in response.json()["detail"]


def test_unsafe_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "bad id\nvalue"})

    assert response.headers["X-Request-ID"] != "bad id\nvalue"


def test_an_empty_signing_key_falls_back_in_development() -> None:
    from app.core.config import Settings

    settings = Settings(_env_file=None, auth_secret_key="")  # type: ignore[call-arg]

    assert settings.token_signing_key == DEVELOPMENT_SIGNING_KEY
