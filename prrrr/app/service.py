import re

from app.models import (
    ListingInput,
    ListingResult,
    ProviderError,
    ProviderRequest,
    StoredRequest,
    new_request_id,
)
from app.storage import Storage


PHONE_PATTERN = re.compile(r"(?:\+?380\d{9}|0\d{9})")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+")


class ListingService:
    def __init__(self, gateway, storage: Storage, telemetry):
        self.gateway = gateway
        self.storage = storage
        self.telemetry = telemetry

    async def create_listing(self, listing: ListingInput, request_id: str | None = None) -> ListingResult:
        request_id = request_id or new_request_id()
        self.telemetry.emit(request_id, "service", "create_listing.start", "started")

        combined_text = f"{listing.brand} {listing.free_text}"
        if PHONE_PATTERN.search(combined_text) or EMAIL_PATTERN.search(combined_text):
            error = ProviderError("pii_detected", "Персональні дані видалено або заблоковано", False)
            self.storage.save(
                StoredRequest(
                    request_id=request_id,
                    input=listing,
                    status="failed",
                    error_kind=error.kind,
                )
            )
            self.telemetry.emit(request_id, "service", "pii_filter", "blocked", error_kind=error.kind)
            raise error

        try:
            provider_response = await self.gateway.generate(
                ProviderRequest(request_id=request_id, input=listing)
            )
            result = provider_response.result
            self.storage.save(
                StoredRequest(
                    request_id=request_id,
                    input=listing,
                    status="completed",
                    result=result,
                )
            )
            self.telemetry.emit(
                request_id,
                "provider",
                "generate",
                "completed",
                provider=provider_response.provider,
            )
            self.telemetry.emit(request_id, "service", "create_listing", "completed")
            return result
        except ProviderError as error:
            self.storage.save(
                StoredRequest(
                    request_id=request_id,
                    input=listing,
                    status="failed",
                    error_kind=error.kind,
                )
            )
            self.telemetry.emit(
                request_id,
                "provider",
                "generate",
                "failed",
                error_kind=error.kind,
            )
            raise
