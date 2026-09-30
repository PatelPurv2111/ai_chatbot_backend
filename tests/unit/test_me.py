from fastapi.testclient import TestClient


def test_me_describes_the_development_user(client: TestClient) -> None:
    body = client.get("/api/v1/me", headers={"X-Development-User": "aastha"}).json()

    assert body == {
        "subject": "dev-aastha",
        "username": "Aastha",
        "roles": ["support"],
        "customer_ids": ["customer-alpha"],
        "site_ids": ["alpha-north"],
        "classifications": ["public", "internal"],
        "auth_mode": "development",
    }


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
        "username": "Rohan",
        "roles": ["soc_analyst"],
        "customer_ids": ["customer-bravo"],
        "site_ids": ["bravo-central"],
    }
    assert len(items) == 10


def test_development_identities_do_not_exist_outside_development(
    client: TestClient, use_settings
) -> None:
    use_settings(app_env="production")

    response = client.get("/api/v1/auth/development-identities")

    assert response.status_code == 404
