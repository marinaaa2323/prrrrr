import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.mock import MockProvider
from app.settings import Settings
from app.storage import InMemoryStorage


@pytest.fixture
def settings(tmp_path):
    return Settings(
        llm_provider="mock",
        llm_model="mock-listing-v1",
        llm_api_key="",
        llm_timeout_s=10,
        db_path=str(tmp_path / "test.db"),
        log_file=str(tmp_path / "test.log"),
        app_version="test",
        mock_delay_ms=1,
        mock_failure_rate=0,
        mock_failure_kind="unavailable",
    )


@pytest.fixture
def client(settings):
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider("mock-listing-v1", delay_ms=1),
    )
    with TestClient(app) as test_client:
        yield test_client
