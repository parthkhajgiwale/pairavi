import importlib

import pytest
from fastapi.testclient import TestClient

SERVICES = [
    "core_api",
    "drafting",
    "dictation",
    "records",
    "learning",
    "entitlement",
    "modelgateway",
]


@pytest.fixture(params=SERVICES)
def client(request: pytest.FixtureRequest) -> TestClient:
    module = importlib.import_module(f"pairavi.services.{request.param}.main")
    return TestClient(module.app)


def test_healthz(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_readyz_without_database_configured(client: TestClient) -> None:
    assert client.get("/readyz").status_code == 200


def test_request_id_is_minted(client: TestClient) -> None:
    assert len(client.get("/healthz").headers["x-request-id"]) == 32


def test_request_id_is_propagated(client: TestClient) -> None:
    r = client.get("/healthz", headers={"x-request-id": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"
