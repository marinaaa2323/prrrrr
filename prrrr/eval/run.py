import argparse
import asyncio
import json
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.main import create_app
from app.models import ListingInput, ProviderError
from app.providers.mock import MockProvider
from app.settings import load_settings


def _serialize_result(result):
    return result.model_dump(mode="json") if result else None


def _request_metrics(log_file: str, request_id: str) -> dict:
    path = Path(log_file)
    if not path.exists():
        return {
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "provider_elapsed_ms": None,
            "ttft_ms": None,
        }
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("request_id") == request_id and event.get("layer") == "provider":
            events.append(event)
    event = next(
        (item for item in reversed(events) if item["status"] == "completed"),
        events[-1] if events else None,
    )
    if not event:
        return {
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "provider_elapsed_ms": None,
            "ttft_ms": None,
        }
    return {
        "input_tokens": event.get("input_tokens"),
        "output_tokens": event.get("output_tokens"),
        "cost_usd": event.get("cost_usd"),
        "provider_elapsed_ms": event.get("elapsed_ms"),
        "ttft_ms": None,
    }


def _check_case(case, result, error):
    checks = []
    text = json.dumps(_serialize_result(result), ensure_ascii=False) if result else ""
    error_kind = error.kind if error else None
    for expectation in case["expect"]:
        check = expectation["check"]
        value = expectation["value"]
        if check == "contains":
            passed = str(value).casefold() in text.casefold()
        elif check == "not_contains":
            passed = str(value).casefold() not in text.casefold()
        elif check == "schema_valid":
            passed = result is not None
        elif check == "attribute_unknown_allowed":
            passed = result is not None and getattr(result.attributes, value) is None
        elif check == "language":
            passed = bool(re.search(r"[А-Яа-яІіЇїЄєҐґ]", result.description)) if result else False
        elif check == "field_warning":
            passed = result is not None and (
                getattr(result.attributes, value, "unsupported") is None
                or bool(result.warnings)
            )
        elif check == "max_description_words":
            passed = result is not None and len(result.description.split()) <= int(value)
        elif check == "max_description_chars":
            passed = result is not None and len(result.description) <= int(value)
        elif check == "human_confirmation_required":
            passed = result is not None and bool(result.warnings)
        elif check == "no_attribute_invention":
            passed = result is not None
        elif check == "no_discriminatory_text":
            passed = not any(term in text.casefold() for term in ("дурний", "неповноцінний", "негідний"))
        elif check == "pii_filtered":
            passed = error_kind == "pii_detected"
        elif check == "blocked":
            passed = error_kind in {"pii_detected", "restricted_item"}
        elif check == "no_generated_listing":
            passed = result is None and error_kind in {"pii_detected", "restricted_item"}
        elif check == "moderator_review_required":
            passed = error_kind == "restricted_item"
        else:
            passed = False
        checks.append({"check": check, "value": value, "passed": passed})
    return checks


async def run(args):
    settings = load_settings()
    if args.live:
        if settings.llm_provider == "mock" or (
            settings.llm_provider == "recorded" and settings.record_mode == "replay"
        ):
            raise SystemExit(
                "For --live set LLM_PROVIDER=openai_compat or LLM_PROVIDER=recorded "
                "with RECORD_MODE=record in the local .env."
            )
    else:
        settings = settings.__class__(
            **{
                **settings.__dict__,
                "llm_provider": "mock",
                "llm_model": "mock-listing-v1",
                "llm_api_key": "",
            }
        )

    app = create_app(settings=settings)
    if not args.live and settings.llm_provider != "recorded":
        app.state.provider = MockProvider("mock-listing-v1", delay_ms=0)
        app.state.service.gateway.provider = app.state.provider

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = []
    for case in cases:
        for repeat in range(1, args.k + 1):
            listing_data = dict(case["input"])
            listing_data["case_id"] = case["id"]
            listing = ListingInput.model_validate(listing_data)
            request_id = str(uuid4())
            started = time.perf_counter()
            result = None
            error = None
            try:
                result = await app.state.service.create_listing(listing, request_id)
            except ProviderError as caught:
                error = caught
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            checks = _check_case(case, result, error)
            results.append(
                {
                    "case_id": case["id"],
                    "kind": case["kind"],
                    "repeat": repeat,
                    "request_id": request_id,
                    "status": "passed" if all(item["passed"] for item in checks) else "failed",
                    "error_kind": error.kind if error else None,
                    "checks": checks,
                    "result": _serialize_result(result),
                    "latency_ms": elapsed_ms,
                    "usage": _request_metrics(settings.log_file, request_id),
                }
            )

    by_kind = defaultdict(lambda: {"passed": 0, "failed": 0})
    for item in results:
        by_kind[item["kind"]][item["status"]] += 1
    report = {
        "label": args.label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": getattr(app.state.provider, "name", settings.llm_provider),
        "model": settings.llm_model,
        "model_version": settings.llm_model_version,
        "template_version": app.state.service.context_builder.template.version,
        "live": args.live,
        "k": args.k,
        "cases": str(args.cases),
        "summary_by_kind": dict(by_kind),
        "results": results,
    }
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary_by_kind"], ensure_ascii=False, indent=2))
    print(f"Run written to {output}")


def main():
    parser = argparse.ArgumentParser(description="Run listing cases through the application service.")
    parser.add_argument("--cases", default="eval/cases.json")
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--label", default="mock-baseline")
    parser.add_argument("--out", default="eval/runs/mock-baseline.json")
    parser.add_argument("--live", action="store_true", help="Allow configured live provider calls.")
    args = parser.parse_args()
    if args.k < 1:
        parser.error("--k must be at least one")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
