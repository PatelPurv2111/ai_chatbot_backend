from collections.abc import Callable

from fastapi.testclient import TestClient

from app.domain.users.model import UserRecord
from tests.conftest import bearer, sign_in


def test_me_describes_the_development_user(client: TestClient) -> None:
    body = client.get("/api/v1/me", headers={"X-Development-User": "aastha"}).json()

    assert body == {
        "subject": "dev-aastha",
        "username": "Aastha",
        "email": None,
        "roles": ["support"],
        "customer_ids": ["customer-alpha"],
        "site_ids": ["alpha-north"],
        "classifications": ["public", "internal"],
        "ticket_access": {"Network": "comment", "Security": "read", "Access": "work"},
        "permissions": [],
        "auth_mode": "development",
    }


def test_me_describes_a_signed_in_account(
    client: TestClient, make_account: Callable[..., UserRecord]
) -> None:
    account = make_account("md@company.test", "managing_director", name="Jane")
    token = sign_in(client, "md@company.test")

    body = client.get("/api/v1/me", headers=bearer(token)).json()

    assert body["subject"] == str(account.id)
    assert body["email"] == "md@company.test"
    assert body["auth_mode"] == "password"
    assert body["permissions"] == [
        "users.manage",
        "users.manage_all",
        "knowledge.restricted",
    ]
    assert set(body["ticket_access"].values()) == {"manage"}


def test_restricted_readers_see_restricted_classification(client: TestClient) -> None:
    body = client.get("/api/v1/me", headers={"X-Development-User": "rohan"}).json()

    assert body["classifications"] == ["public", "internal", "restricted"]


def test_me_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/v1/me").status_code == 401


def test_development_identities_are_listed_in_development(client: TestClient) -> None:
    items = client.get("/api/v1/auth/development-identities").json()["items"]

    rohan = next(item for item in items if item["key"] == "rohan")
    assert rohan == {
        "key": "rohan",
        "email": "rohan@alterego-technology.com",
        "username": "Rohan",
        "roles": ["soc_analyst"],
        "customer_ids": ["customer-bravo"],
        "site_ids": ["bravo-central"],
    }
    assert len(items) == 12


def test_development_identities_do_not_exist_outside_development(
    client: TestClient, use_settings
) -> None:
    use_settings(app_env="production")

    response = client.get("/api/v1/auth/development-identities")

    assert response.status_code == 404


def test_the_role_catalog_is_the_enforced_table(client: TestClient) -> None:
    body = client.get(
        "/api/v1/auth/roles", headers={"X-Development-User": "milind"}
    ).json()

    assert body["categories"] == ["Network", "Security", "Access"]
    assert [level["key"] for level in body["levels"]] == [
        "none",
        "read",
        "comment",
        "work",
        "manage",
    ]
    noc = next(role for role in body["roles"] if role["key"] == "noc_team_lead")
    assert noc["label"] == "NOC Team Lead"
    assert noc["tickets"] == {
        "Network": "manage",
        "Security": "read",
        "Access": "manage",
    }
    assert len(body["roles"]) == 10
    assert noc["can_create"] == [
        "support",
        "junior_network_engineer",
        "it_ot_specialist",
    ]
    support = next(role for role in body["roles"] if role["key"] == "support")
    assert support["can_create"] == []
