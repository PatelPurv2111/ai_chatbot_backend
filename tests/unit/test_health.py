from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_live_health_check_includes_request_id() -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "test-request"})

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["X-Request-ID"] == "test-request"


def test_openapi_includes_health_endpoints() -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert "/health/live" in response.json()["paths"]
    assert "/health/ready" in response.json()["paths"]
