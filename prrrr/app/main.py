import time
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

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
from app.service import ListingService
from app.settings import load_settings
from app.storage import InMemoryStorage, SQLiteStorage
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
    else:
        provider = OpenAICompatProvider(settings.llm_model)

    gateway = ProviderGateway(provider)
    service = ListingService(gateway, storage, telemetry)

    app.state.settings = settings
    app.state.storage = storage
    app.state.provider = provider
    app.state.service = service
    app.state.telemetry = telemetry

    def status_for(error_kind: str) -> int:
        return {
            "validation_error": 422,
            "bad_request": 400,
            "not_found": 404,
            "conflict": 409,
            "pii_detected": 422,
            "rate_limit": 429,
            "timeout": 504,
            "mid_stream": 504,
            "provider_unavailable": 503,
            "unavailable": 503,
            "invalid_json": 503,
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
        return JSONResponse(status_code=status_for(error.kind), content=envelope.model_dump())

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
        return JSONResponse(status_code=422, content=envelope.model_dump())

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
            mode="mock" if provider_override is not None or settings.llm_provider == "mock" else "real",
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
            return JSONResponse(status_code=status_for(error.kind), content=envelope.model_dump())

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
            return JSONResponse(status_code=404, content=envelope.model_dump())
        return record

    return app


app = create_app()
