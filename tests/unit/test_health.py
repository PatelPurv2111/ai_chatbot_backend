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


def test_readiness_reports_a_missing_chat_model(monkeypatch) -> None:
    import asyncio

    import httpx

    from app.core.config import Settings
    from app.services import readiness

    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        return httpx.Response(200)

    monkeypatch.setattr(
        readiness.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    settings = Settings(_env_file=None, llm_model="qwen2.5:3b")  # type: ignore[call-arg]

    services = asyncio.run(readiness.check_dependencies(settings))

    assert services["ollama"] == {"status": "ok"}
    assert services["chat_model"] == {"status": "missing"}
