from datetime import datetime, timezone
import base64
import binascii
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhotoInput(StrictModel):
    data_uri: str = Field(max_length=14_000_000)

    @field_validator("data_uri")
    @classmethod
    def validate_data_uri(cls, value: str) -> str:
        try:
            header, encoded = value.split(",", 1)
            mime_type = header.removeprefix("data:").removesuffix(";base64")
            if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
                raise ValueError("Фото мають бути JPEG, PNG або WebP")
            decoded = base64.b64decode(encoded, validate=True)
            if not decoded or len(decoded) > 10 * 1024 * 1024:
                raise ValueError("Розмір фото має бути від 1 байта до 10 МБ")
        except (ValueError, binascii.Error) as error:
            raise ValueError("Некоректне фото у форматі data URI") from error
        return value

    @property
    def mime_type(self) -> str:
        return self.data_uri.split(";", 1)[0].removeprefix("data:")

    @property
    def size_bytes(self) -> int:
        encoded = self.data_uri.split(",", 1)[1]
        padding = len(encoded) - len(encoded.rstrip("="))
        return (len(encoded) * 3 // 4) - padding


class ListingInput(StrictModel):
    photo_count: int = Field(ge=1, le=4)
    brand: str = Field(default="", max_length=60)
    size: str = Field(default="", max_length=20)
    condition: Literal["нове", "як нове", "гарний", "з носом", "пошкоджене"]
    price_uah: int = Field(gt=0, le=999999)
    city: str = Field(min_length=1, max_length=80)
    style: Literal["короткий", "детальний", "святковий"] = "короткий"
    free_text: str = Field(default="", max_length=500)
    case_id: str | None = None
    photo_quality: Literal["good", "blurry_dark"] | None = None
    photos: list[PhotoInput] = Field(default_factory=list, exclude=True, max_length=4)

    @field_validator("brand", "size", "city", "free_text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_photo_count(self):
        if self.photos and len(self.photos) != self.photo_count:
            raise ValueError("photo_count має відповідати кількості переданих фото")
        return self


class ListingAttributes(StrictModel):
    type: str | None = Field(max_length=60)
    brand: str | None = Field(max_length=60)
    size: str | None = Field(max_length=20)
    color: str | None = Field(max_length=30)
    condition: Literal["нове", "як нове", "гарний", "з носом", "пошкоджене"] | None


class ListingResult(StrictModel):
    title: str = Field(min_length=1, max_length=90)
    description: str = Field(min_length=20, max_length=250)
    attributes: ListingAttributes
    price_uah: int = Field(gt=0, le=999999)
    city: str = Field(min_length=1, max_length=80)
    warnings: list[str] = Field(max_length=10)
    provider_kind: Literal["main", "fallback", "cache", "mock", "recorded"] = "main"
    model: str | None = Field(default=None, max_length=120)
    checks: list[str] = Field(default_factory=list, max_length=20)
    missing: list[str] = Field(default_factory=list, max_length=20)
    sources: list[str] = Field(default_factory=list, max_length=20)


class ListingEdit(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=90)
    description: str | None = Field(default=None, min_length=20, max_length=250)
    attributes: ListingAttributes | None = None
    price_uah: int | None = Field(default=None, gt=0, le=999999)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    warnings: list[str] | None = Field(default=None, max_length=10)


class ProviderRequest(StrictModel):
    request_id: str
    input: ListingInput
    messages: list[dict[str, Any]] = Field(default_factory=list)
    template_version: str
    context_manifest: list[dict[str, Any]]
    temperature: float = Field(ge=0, le=2)
    max_tokens: int = Field(gt=0, le=4096)
    repair_hint: str | None = None


class ProviderUsage(StrictModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    elapsed_ms: int = Field(ge=0)
    ttft_ms: int | None


class ProviderResponse(StrictModel):
    provider: str
    model: str
    model_version: str
    result: ListingResult
    usage: ProviderUsage


class StoredRequest(StrictModel):
    request_id: str
    input: ListingInput
    status: Literal["completed", "failed"]
    result: ListingResult | None = None
    original_result: ListingResult | None = None
    edited: bool = False
    confirmed: bool = False
    error_kind: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class APIError(StrictModel):
    kind: str
    message: str
    retryable: bool
    request_id: str


class ErrorEnvelope(StrictModel):
    error: APIError


class HealthResponse(StrictModel):
    status: Literal["ok", "degraded"]
    version: str
    provider: str
    model: str
    mode: Literal["mock", "recorded", "real"]
    storage: Literal["ok", "degraded"]
    extra: dict[str, str]
    uptime_s: int


class ProviderError(Exception):
    def __init__(
        self,
        kind: str,
        message: str,
        retryable: bool,
        repair_hint: str | None = None,
        usage: ProviderUsage | None = None,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable
        self.repair_hint = repair_hint
        self.usage = usage
        self.retry_after = retry_after


def new_request_id() -> str:
    return str(uuid4())
