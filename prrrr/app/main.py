import time
from pathlib import Path

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from app.budget import DailyBudget
from app.gateway import ProviderGateway
from app.errors import ERROR_CATALOG
from app.reliability import CircuitBreaker, TTLCache, UserRateLimit
from app.models import (
    ErrorEnvelope,
    HealthResponse,
    ListingInput,
    ListingEdit,
    ListingResult,
    ProviderError,
    StoredRequest,
    new_request_id,
)
from app.providers.mock import MockProvider
from app.providers.openai_compat import OpenAICompatProvider
from app.providers.recorded import RecordedProvider
from app.prompting import PromptContextBuilder, PromptTemplate
from app.service import ListingService
from app.settings import load_settings
from app.storage import SQLiteStorage
from app.telemetry import RequestTelemetry


def create_app(settings=None, storage_override=None, provider_override=None):
    settings = settings or load_settings()
    app = FastAPI(title="DressListing AI", version=settings.app_version)
    started_at = time.monotonic()

    telemetry = RequestTelemetry(settings.log_file)
    storage = storage_override or SQLiteStorage(settings.db_path)

    if provider_override is not None:
        provider = provider_override
    elif settings.llm_provider == "mock":
        provider = MockProvider(
            settings.llm_model,
            settings.mock_delay_ms,
            settings.mock_failure_rate,
            settings.mock_failure_kind,
        )
    elif settings.llm_provider == "openai_compat":
        provider = OpenAICompatProvider(
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout_s=settings.llm_timeout_s,
            model_version=settings.llm_model_version,
            input_price_per_million=settings.input_price_per_million,
            output_price_per_million=settings.output_price_per_million,
        )
    else:
        live_provider = None
        if settings.record_mode in {"record", "passthrough"}:
            live_provider = OpenAICompatProvider(
                model=settings.llm_model,
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
                timeout_s=settings.llm_timeout_s,
                model_version=settings.llm_model_version,
                input_price_per_million=settings.input_price_per_million,
                output_price_per_million=settings.output_price_per_million,
            )
        provider = RecordedProvider(
            mode=settings.record_mode,
            recordings_dir=settings.recordings_dir,
            model=settings.llm_model,
            model_version=settings.llm_model_version,
            live_provider=live_provider,
        )

    breaker = CircuitBreaker(settings.breaker_threshold, settings.breaker_recovery_s)
    fallback = None if provider_override is not None else MockProvider(
        "mock-listing-v1",
        delay_ms=min(settings.mock_delay_ms, 250),
    ) if settings.llm_fallback == "mock" else None
    gateway = ProviderGateway(
        provider,
        fallback=fallback,
        breaker=breaker,
        telemetry=telemetry,
        retry_attempts=settings.retry_attempts,
        retry_base_s=settings.retry_base_s,
        retry_max_s=settings.retry_max_s,
        attempt_timeout_s=settings.attempt_timeout_s,
        idle_timeout_s=settings.idle_timeout_s,
        total_timeout_s=settings.total_timeout_s,
        concurrency=settings.provider_concurrency,
    )
    cache = TTLCache(settings.db_path, ttl_seconds=settings.cache_ttl_s) if settings.cache_enabled else None
    user_limits = UserRateLimit(settings.user_rate_limit, settings.user_rate_window_s)
    template = PromptTemplate.load(settings.template_path)
    is_live = settings.llm_provider == "openai_compat" or (
        settings.llm_provider == "recorded"
        and settings.record_mode in {"record", "passthrough"}
    )
    max_cost = 0.0
    if is_live:
        max_cost = 2 * (
            settings.max_context_tokens * settings.input_price_per_million
            + settings.max_output_tokens * settings.output_price_per_million
        ) / 1_000_000
    service = ListingService(
        gateway,
        storage,
        telemetry,
        PromptContextBuilder(storage, template, settings.max_context_tokens),
        DailyBudget(settings.db_path, settings.budget_daily_usd),
        max_cost,
        settings.max_output_tokens,
        cache=cache,
        cache_enabled=settings.cache_enabled,
        template_version="listing-template-v1",
        schema_version="ListingResult@1",
        ai_enabled=settings.ai_enabled,
    )

    app.state.settings = settings
    app.state.storage = storage
    app.state.provider = provider
    app.state.service = service
    app.state.telemetry = telemetry
    app.state.breaker = breaker
    app.state.gateway = gateway

    def status_for(error_kind: str) -> int:
        catalog_status = ERROR_CATALOG.get(error_kind)
        if catalog_status:
            return catalog_status[0]
        return {
            "validation_error": 422,
            "not_found": 404,
            "conflict": 409,
            "pii_detected": 422,
            "rate_limit": 429,
            "budget": 429,
            "timeout": 504,
            "mid_stream": 504,
            "provider_unavailable": 503,
            "unavailable": 503,
            "invalid_json": 502,
            "invalid_output": 502,
            "auth": 502,
            "bad_request": 502,
            "recording_missing": 503,
            "invalid_recording": 503,
            "recording_requires_eval_case": 400,
            "context_budget": 413,
            "restricted_item": 422,
            "not_implemented": 501,
        }.get(error_kind, 503)

    @app.exception_handler(ProviderError)
    async def provider_error_handler(request: Request, error: ProviderError):
        request_id = getattr(request.state, "request_id", new_request_id())
        envelope = ErrorEnvelope(
            error={
                "kind": error.kind,
                "message": error.message,
                "retryable": error.retryable,
                "request_id": request_id,
            }
        )
        headers = {"X-Request-ID": request_id}
        if error.kind in {"rate_limit", "budget"}:
            headers["Retry-After"] = str(int(error.retry_after or 60))
        return JSONResponse(
            status_code=status_for(error.kind),
            content=envelope.model_dump(),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, error: RequestValidationError):
        request_id = getattr(request.state, "request_id", new_request_id())
        fields = {}
        for issue in error.errors():
            loc = issue.get("loc", ())
            field = str(loc[-1]) if loc else "request"
            fields.setdefault(field, []).append(issue.get("msg", "Некоректне значення"))
        envelope = ErrorEnvelope(
            error={
                "kind": "validation_error",
                "message": "Некоректні дані входу",
                "retryable": False,
                "request_id": request_id,
            }
        )
        body = envelope.model_dump()
        body["fields"] = fields
        return JSONResponse(
            status_code=422,
            content=body,
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(Exception)
    async def internal_error_handler(request: Request, error: Exception):
        request_id = getattr(request.state, "request_id", new_request_id())
        envelope = ErrorEnvelope(error={
            "kind": "internal",
            "message": "Сталася несподівана помилка застосунку",
            "retryable": False,
            "request_id": request_id,
        })
        if hasattr(app.state, "telemetry"):
            app.state.telemetry.emit(request_id, "api", "unhandled_exception", "failed", error_kind="internal")
        return JSONResponse(
            status_code=500,
            content=envelope.model_dump(),
            headers={"X-Request-ID": request_id},
        )

    @app.get("/", include_in_schema=False)
    async def index():
        static_path = Path(__file__).parent / "static" / "index.html"
        return FileResponse(static_path)

    @app.get("/api/health", response_model=HealthResponse)
    async def health():
        try:
            storage_ok = "ok" if hasattr(storage, "records") or hasattr(storage, "get") else "degraded"
        except Exception:
            storage_ok = "degraded"
        return HealthResponse(
            status="ok",
            version=settings.app_version,
            provider=getattr(provider, "name", settings.llm_provider),
            model=getattr(provider, "model", settings.llm_model),
            mode=(
                "mock"
                if provider_override is not None or settings.llm_provider == "mock"
                else "recorded"
                if settings.llm_provider == "recorded" and settings.record_mode == "replay"
                else "real"
            ),
            storage=storage_ok,
            extra={
                "index": "not_loaded",
                "verifier": "planned_for_pr16",
                "breaker": breaker.snapshot()["state"],
                "ai_enabled": "true" if settings.ai_enabled else "false",
            },
            uptime_s=int(time.monotonic() - started_at),
        )

    @app.get("/api/ui-config")
    async def ui_config():
        schema = ListingInput.model_json_schema()
        properties = schema["properties"]
        return {
            "limits": {
                "photo_count": {"min": 1, "max": 4},
                "brand": {"maxLength": properties["brand"]["maxLength"]},
                "size": {"maxLength": properties["size"]["maxLength"]},
                "city": {
                    "minLength": properties["city"]["minLength"],
                    "maxLength": properties["city"]["maxLength"],
                },
                "free_text": {"maxLength": properties["free_text"]["maxLength"]},
                "price_uah": {
                    "min": properties["price_uah"]["exclusiveMinimum"],
                    "max": properties["price_uah"]["maximum"],
                },
                "photo": {"mimeTypes": ["image/jpeg", "image/png", "image/webp"], "maxBytes": 10 * 1024 * 1024},
            },
            "condition": properties["condition"]["enum"],
            "style": properties["style"]["enum"],
        }

    @app.post("/api/listings", response_model=ListingResult)
    async def create_listing(
        listing: ListingInput,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        cache_control: str | None = Header(default=None, alias="X-Cache-Control"),
    ):
        allowed, retry_after = user_limits.check("local")
        if not allowed:
            request_id = new_request_id()
            envelope = ErrorEnvelope(error={
                "kind": "user_rate_limit",
                "message": "Занадто багато запитів за короткий час",
                "retryable": True,
                "request_id": request_id,
            })
            return JSONResponse(
                status_code=429,
                content=envelope.model_dump(),
                headers={"Retry-After": str(retry_after), "X-Request-ID": request_id},
            )
        request_id = idempotency_key or new_request_id()
        if idempotency_key:
            existing = storage.get(request_id)
            if existing and existing.status == "completed" and existing.result:
                response.headers["X-Request-ID"] = request_id
                return existing.result
        response.headers["X-Request-ID"] = request_id
        telemetry.emit(request_id, "api", "POST /api/listings", "started")
        try:
            result = await service.create_listing(
                listing,
                request_id,
                bypass_cache=cache_control == "bypass",
            )
            return result
        except ProviderError as error:
            envelope = ErrorEnvelope(
                error={
                    "kind": error.kind,
                    "message": error.message,
                    "retryable": error.retryable,
                    "request_id": request_id,
                }
            )
            telemetry.emit(request_id, "api", "POST /api/listings", "failed", error_kind=error.kind)
            headers = {"X-Request-ID": request_id}
            if error.kind in {"rate_limit", "budget"}:
                headers["Retry-After"] = str(int(error.retry_after or 60))
            body = envelope.model_dump()
            if error.kind in {"pii_detected", "restricted_item"}:
                body["fields"] = {"free_text": [error.message]}
            return JSONResponse(
                status_code=status_for(error.kind),
                content=body,
                headers=headers,
            )

    @app.patch("/api/listings/{request_id}", response_model=StoredRequest)
    async def edit_listing(request_id: str, edit: ListingEdit):
        record = storage.get(request_id)
        if record is None or record.status != "completed" or record.result is None:
            envelope = ErrorEnvelope(error={
                "kind": "not_found",
                "message": "Запис для редагування не знайдено",
                "retryable": False,
                "request_id": request_id,
            })
            return JSONResponse(status_code=404, content=envelope.model_dump())

        updates = edit.model_dump(exclude_unset=True)
        corrected = record.result.model_copy(update=updates)
        if (
            corrected.price_uah != record.input.price_uah
            or corrected.city != record.input.city
        ):
            envelope = ErrorEnvelope(error={
                "kind": "conflict",
                "message": "Ціна та місто мають збігатися з перевіреними даними форми",
                "retryable": False,
                "request_id": request_id,
            })
            return JSONResponse(status_code=409, content=envelope.model_dump())

        original = record.original_result or record.result
        updated = record.model_copy(update={
            "result": corrected,
            "original_result": original,
            "edited": True,
        })
        storage.save(updated)
        return updated

    @app.post("/api/listings/{request_id}/confirm")
    async def confirm_listing(request_id: str):
        record = storage.get(request_id)
        if record is None or record.status != "completed" or record.result is None:
            envelope = ErrorEnvelope(error={
                "kind": "not_found",
                "message": "Запис для підтвердження не знайдено",
                "retryable": False,
                "request_id": request_id,
            })
            return JSONResponse(status_code=404, content=envelope.model_dump())
        if record.confirmed:
            return {"request_id": request_id, "status": "confirmed", "result": record.result, "idempotent": True}
        updated = record.model_copy(update={"confirmed": True})
        storage.save(updated)
        return {"request_id": request_id, "status": "confirmed", "result": updated.result, "idempotent": False}

    @app.get("/api/listings/{request_id}")
    async def get_listing(request_id: str):
        record = storage.get(request_id)
        if record is None:
            envelope = ErrorEnvelope(
                error={
                    "kind": "not_found",
                    "message": "Запит із таким request_id не знайдено",
                    "retryable": False,
                    "request_id": request_id,
                }
            )
            return JSONResponse(
                status_code=404,
                content=envelope.model_dump(),
                headers={"X-Request-ID": request_id},
            )
        return record

    return app


app = create_app()
