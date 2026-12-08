from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


class ListingInput(BaseModel):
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

    @field_validator("brand", "size", "city", "free_text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class ListingAttributes(BaseModel):
    type: str | None = None
    brand: str | None = None
    size: str | None = None
    color: str | None = None
    condition: str | None = None


class ListingResult(BaseModel):
    title: str = Field(min_length=1, max_length=90)
    description: str = Field(min_length=20, max_length=250)
    attributes: ListingAttributes
    price_uah: int = Field(gt=0, le=999999)
    city: str = Field(min_length=1, max_length=80)
    warnings: list[str] = Field(default_factory=list)


class ProviderRequest(BaseModel):
    request_id: str
    input: ListingInput


class ProviderResponse(BaseModel):
    provider: str
    model: str
    result: ListingResult


class StoredRequest(BaseModel):
    request_id: str
    input: ListingInput
    status: Literal["completed", "failed"]
    result: ListingResult | None = None
    error_kind: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class APIError(BaseModel):
    kind: str
    message: str
    retryable: bool
    request_id: str


class ErrorEnvelope(BaseModel):
    error: APIError


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    provider: str
    model: str
    mode: Literal["mock", "real"]
    storage: Literal["ok", "degraded"]
    extra: dict[str, str]
    uptime_s: int


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, retryable: bool):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable


def new_request_id() -> str:
    return str(uuid4())
