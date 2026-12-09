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
from app.prompting import PromptContextBuilder, PromptTemplate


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


def test_browser_interface_collects_photos_and_displays_listing(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'type="file"' in response.text
    assert 'name="photos"' in response.text
    assert 'id="provider-mode"' in response.text
    assert "showProviderMode" in response.text
    assert "Скопіювати" in response.text


def test_api_accepts_photo_data_uri(client):
    response = client.post(
        "/api/listings",
        json={
            **VALID_INPUT,
            "photo_count": 1,
            "photos": [{"data_uri": "data:image/png;base64,AA=="}],
        },
    )
    assert response.status_code == 200
    assert response.json()["price_uah"] == VALID_INPUT["price_uah"]


def test_application_service_without_http(settings):
    telemetry = RequestTelemetry(settings.log_file)
    storage = InMemoryStorage()
    context_builder = PromptContextBuilder(
        storage,
        PromptTemplate.load(settings.template_path),
        settings.max_context_tokens,
    )
    service = ListingService(
        ProviderGateway(MockProvider("mock-listing-v1", delay_ms=1)),
        storage,
        telemetry,
        context_builder,
        max_output_tokens=settings.max_output_tokens,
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
    assert response.headers["X-Request-ID"] == response.json()["error"]["request_id"]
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


def test_pii_is_rejected_without_logging_or_persisting_value(client, settings):
    private_phone = "+380991234567"
    response = client.post(
        "/api/listings",
        json={**VALID_INPUT, "free_text": f"Куртка, телефон {private_phone}"},
    )
    assert response.status_code == 422
    assert response.headers["X-Request-ID"] == response.json()["error"]["request_id"]
    assert response.json()["error"]["kind"] == "pii_detected"
    assert private_phone not in response.text
    assert private_phone not in open(settings.log_file, encoding="utf-8").read()


def test_street_address_is_rejected_before_provider_call(client, settings):
    private_address = "вул. Хрещатик 10"
    response = client.post(
        "/api/listings",
        json={**VALID_INPUT, "free_text": f"Зустріч біля {private_address}"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["kind"] == "pii_detected"
    assert private_address not in open(settings.log_file, encoding="utf-8").read()


def test_health_never_exposes_configured_key(settings):
    settings = settings.__class__(**{**settings.__dict__, "llm_api_key": "do-not-expose-this"})
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider("mock-listing-v1", delay_ms=0),
    )
    with TestClient(app) as secret_client:
        response = secret_client.get("/api/health")
    assert response.status_code == 200
    assert "do-not-expose-this" not in response.text


def test_health_for_live_provider_does_not_make_call_or_show_key(settings):
    live_settings = settings.__class__(
        **{
            **settings.__dict__,
            "llm_provider": "openai_compat",
            "llm_model": "gemini-3.5-flash-lite",
            "llm_api_key": "do-not-expose-this",
        }
    )
    app = create_app(settings=live_settings, storage_override=InMemoryStorage())
    with TestClient(app) as live_client:
        response = live_client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["provider"] == "openai_compat"
    assert response.json()["model"] == "gemini-3.5-flash-lite"
    assert "do-not-expose-this" not in response.text


def test_invalid_mock_output_is_controlled_after_single_retry(settings):
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider(
            "mock-listing-v1",
            delay_ms=0,
            failure_rate=1,
            failure_kind="invalid_json",
        ),
    )
    with TestClient(app) as failing_client:
        response = failing_client.post("/api/listings", json=VALID_INPUT)
    assert response.status_code == 502
    assert response.json()["error"]["kind"] == "invalid_output"
    assert "raw" not in response.text.casefold()


def test_full_api_variant_edit_confirm_and_reload(client):
    key = "11111111-1111-1111-1111-111111111111"
    created = client.post("/api/listings", json=VALID_INPUT, headers={"Idempotency-Key": key})
    assert created.status_code == 200
    request_id = created.headers["X-Request-ID"]

    repeated = client.post("/api/listings", json=VALID_INPUT, headers={"Idempotency-Key": key})
    assert repeated.status_code == 200
    assert repeated.headers["X-Request-ID"] == request_id

    reloaded = client.get(f"/api/listings/{request_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["status"] == "completed"
    assert reloaded.json()["result"]["provider_kind"] == "mock"

    edited = client.patch(
        f"/api/listings/{request_id}",
        json={"title": "Куртка Mango — перевірена правкою", "description": "Перевірений опис оголошення Mango для продажу куртки."},
    )
    assert edited.status_code == 200
    assert edited.json()["edited"] is True
    assert edited.json()["original_result"] != edited.json()["result"]

    confirmed = client.post(f"/api/listings/{request_id}/confirm")
    repeated_confirm = client.post(f"/api/listings/{request_id}/confirm")
    assert confirmed.json()["status"] == "confirmed"
    assert repeated_confirm.json()["idempotent"] is True


def test_full_api_failure_format_and_ui_config(client):
    config = client.get("/api/ui-config")
    assert config.status_code == 200
    assert config.json()["limits"]["brand"]["maxLength"] == 60
    assert config.json()["limits"]["photo"]["maxBytes"] == 10 * 1024 * 1024

    invalid = client.post("/api/listings", json={**VALID_INPUT, "city": "", "price_uah": 0})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["kind"] == "validation_error"
    assert "city" in invalid.json()["fields"] or "price_uah" in invalid.json()["fields"]
