import time
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from app.budget import DailyBudget
from app.gateway import ProviderGateway
from app.models import (
    ErrorEnvelope,
    HealthResponse,
    ListingInput,
    ListingResult,
    ProviderError,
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

    gateway = ProviderGateway(provider)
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
    )

    app.state.settings = settings
    app.state.storage = storage
    app.state.provider = provider
    app.state.service = service
    app.state.telemetry = telemetry

    def status_for(error_kind: str) -> int:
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
        return JSONResponse(
            status_code=status_for(error.kind),
            content=envelope.model_dump(),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, error: RequestValidationError):
        request_id = getattr(request.state, "request_id", new_request_id())
        envelope = ErrorEnvelope(
            error={
                "kind": "validation_error",
                "message": "Некоректні дані входу",
                "retryable": False,
                "request_id": request_id,
            }
        )
        return JSONResponse(
            status_code=422,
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
            extra={"index": "not_loaded", "verifier": "planned_for_pr16"},
            uptime_s=int(time.monotonic() - started_at),
        )

    @app.post("/api/listings", response_model=ListingResult)
    async def create_listing(listing: ListingInput, response: Response):
        request_id = new_request_id()
        response.headers["X-Request-ID"] = request_id
        telemetry.emit(request_id, "api", "POST /api/listings", "started")
        try:
            result = await service.create_listing(listing, request_id)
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
            return JSONResponse(
                status_code=status_for(error.kind),
                content=envelope.model_dump(),
                headers={"X-Request-ID": request_id},
            )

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
