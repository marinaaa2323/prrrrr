import json
import asyncio

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import ListingInput
from app.providers.mock import MockProvider
from app.service import ListingService
from app.settings import Settings
from app.storage import InMemoryStorage
from app.telemetry import RequestTelemetry
from app.gateway import ProviderGateway


VALID_INPUT = {
    "photo_count": 2,
    "brand": "Mango",
    "size": "M",
    "condition": "як нове",
    "price_uah": 1200,
    "city": "Львів",
    "style": "короткий",
    "free_text": "Сірий піджак",
}


def test_api_request_through_mock_provider(client, settings):
    response = client.post("/api/listings", json=VALID_INPUT)
    assert response.status_code == 200
    assert response.headers["X-Request-ID"]

    body = response.json()
    assert body["title"]
    assert body["description"]
    assert body["attributes"]["brand"] == "Mango"
    assert body["price_uah"] == 1200
    assert body["city"] == "Львів"

    log_lines = open(settings.log_file, encoding="utf-8").read().splitlines()
    request_id = response.headers["X-Request-ID"]
    assert log_lines
    assert all(request_id in line for line in log_lines)


def test_application_service_without_http(settings):
    telemetry = RequestTelemetry(settings.log_file)
    storage = InMemoryStorage()
    service = ListingService(
        ProviderGateway(MockProvider("mock-listing-v1", delay_ms=1)),
        storage,
        telemetry,
    )
    listing = ListingInput(**VALID_INPUT)
    result = asyncio.run(service.create_listing(listing, "direct-request-1"))
    assert result.attributes.brand == "Mango"
    assert storage.get("direct-request-1").status == "completed"


def test_provider_failure_is_controlled_error(settings):
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider(
            "mock-listing-v1",
            delay_ms=1,
            failure_rate=1,
            failure_kind="timeout",
        ),
    )
    with TestClient(app) as failing_client:
        response = failing_client.post("/api/listings", json=VALID_INPUT)
    assert response.status_code == 504
    assert set(response.json()["error"]) == {
        "kind",
        "message",
        "retryable",
        "request_id",
    }
    assert response.json()["error"]["kind"] == "timeout"


def test_health_does_not_call_provider(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["provider"] == "mock"
    assert body["mode"] == "mock"
    assert body["extra"]["index"] == "not_loaded"
