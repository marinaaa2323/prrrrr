import argparse
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.mock import MockProvider
from app.settings import Settings
from app.storage import InMemoryStorage


VALID_INPUT = {
    "photo_count": 1,
    "brand": "Mango",
    "size": "M",
    "condition": "як нове",
    "price_uah": 1200,
    "city": "Львів",
    "style": "короткий",
    "free_text": "Сірий піджак",
}


SCENARIOS = {
    "timeout": {"kind": "timeout", "expected_status": 504, "human": "час очікування"},
    "rate_limit": {"kind": "rate_limit", "expected_status": 429, "human": "Ліміт провайдера"},
    "unavailable": {"kind": "provider_unavailable", "expected_status": 503, "human": "Провайдер"},
    "auth": {"kind": "auth", "expected_status": 502, "human": "автентиф"},
    "mid_stream": {"kind": "mid_stream", "expected_status": 504, "human": "Потокова"},
}


def run_scenario(settings, scenario):
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider(
            "mock-listing-v1",
            delay_ms=1,
            failure_rate=1,
            failure_kind=scenario,
        ),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/listings",
            json=VALID_INPUT,
            headers={"Idempotency-Key": f"reliability-{scenario}"},
        )
        health = client.get("/api/health").json()
    body = response.json()
    return {
        "scenario": scenario,
        "http_status": response.status_code,
        "kind": body.get("error", {}).get("kind"),
        "request_id": response.headers.get("X-Request-ID"),
        "retry_after": response.headers.get("Retry-After"),
        "breaker": health["extra"].get("breaker"),
        "error_body": body,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="eval/runs/reliability-failures.json")
    args = parser.parse_args()
    settings = Settings(
        llm_provider="mock",
        llm_model="mock-listing-v1",
        llm_api_key="",
        llm_timeout_s=10,
        db_path="data/reliability-test.db",
        log_file="data/reliability-test.log",
        app_version="reliability-test",
        mock_delay_ms=1,
        mock_failure_rate=1,
        mock_failure_kind="unavailable",
        llm_fallback="none",
        ai_enabled=True,
    )
    results = [run_scenario(settings, name) for name in SCENARIOS]
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"Reliability scenarios written to {output}")


if __name__ == "__main__":
    main()
