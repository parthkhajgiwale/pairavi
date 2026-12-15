import pytest
from fastapi.testclient import TestClient

from pairavi.common.config import get_settings


def test_readyz_503_when_database_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAIRAVI_DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/none")
    get_settings.cache_clear()
    from pairavi.common.app_factory import create_app

    r = TestClient(create_app("core-api")).get("/readyz")
    assert r.status_code == 503
    assert r.json()["failed"] == "database"
    get_settings.cache_clear()
