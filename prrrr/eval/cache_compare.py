import argparse
import asyncio
import json
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import create_app
from app.providers.mock import MockProvider
from app.settings import Settings
from app.storage import InMemoryStorage


INPUT = {
    "photo_count": 1,
    "brand": "Mango",
    "size": "M",
    "condition": "як нове",
    "price_uah": 1200,
    "city": "Львів",
    "style": "короткий",
    "free_text": "Сірий піджак",
}


async def run_stream(cache_enabled, requests):
    db_path = f"data/cache-compare-{cache_enabled}.db"
    log_path = f"data/cache-compare-{cache_enabled}.log"
    Path(db_path).unlink(missing_ok=True)
    Path(log_path).unlink(missing_ok=True)
    settings = Settings(
        llm_provider="mock",
        llm_model="mock-listing-v1",
        llm_api_key="",
        llm_timeout_s=10,
        db_path=db_path,
        log_file=log_path,
        app_version="cache-compare",
        mock_delay_ms=20,
        mock_failure_rate=0,
        mock_failure_kind="unavailable",
        cache_enabled=cache_enabled,
        cache_ttl_s=300,
    )
    app = create_app(
        settings=settings,
        storage_override=InMemoryStorage(),
        provider_override=MockProvider("mock-listing-v1", delay_ms=20),
    )
    from app.models import ListingInput

    durations = []
    provider_kind = []
    for index in range(requests):
        started = time.perf_counter()
        result = await app.state.service.create_listing(
            ListingInput(**INPUT),
            f"cache-compare-{cache_enabled}-{index}",
        )
        durations.append((time.perf_counter() - started) * 1000)
        provider_kind.append(result.provider_kind)
    return {
        "cache_enabled": cache_enabled,
        "requests": requests,
        "duration_ms": durations,
        "provider_kinds": provider_kind,
        "hits": provider_kind.count("cache"),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--seed", type=int, default=1, help="Reserved for replay-compatible streams")
    parser.add_argument("--out", default="eval/runs/cache-compare.json")
    args = parser.parse_args()

    without_cache = asyncio.run(run_stream(False, args.requests))
    with_cache = asyncio.run(run_stream(True, args.requests))
    report = {
        "seed": args.seed,
        "requests": args.requests,
        "without_cache": without_cache,
        "with_cache": with_cache,
    }
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
