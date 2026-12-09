import re
import time
import json
import hashlib

from app.budget import DailyBudget
from app.models import (
    ListingInput,
    ListingResult,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    StoredRequest,
    new_request_id,
)
from app.storage import Storage


PHONE_PATTERN = re.compile(r"(?:\+?380\d{9}|0\d{9})")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+")
ADDRESS_PATTERN = re.compile(
    r"\b(?:вул(?:иця)?|просп(?:ект)?|пров(?:улок)?)\.?\s+[^,.;]{2,60}\s+\d+[A-Za-zА-Яа-я]?\b",
    re.IGNORECASE,
)
URL_PATTERN = re.compile(r"https?://|www\.", re.IGNORECASE)
NUMBER_PATTERN = re.compile(r"\d+")
RESTRICTED_ITEM_PATTERN = re.compile(r"(уніформ|форма).{0,30}(служб|поліц|правопоряд)", re.IGNORECASE)
KNOWN_SIZES = {
    "xxs", "xs", "s", "m", "l", "xl", "xxl", "2xl", "3xl",
    "one size", "універсальний",
}


def _known_size(value: str) -> bool:
    normalized = value.strip().casefold()
    return normalized in KNOWN_SIZES or (
        normalized.isdigit() and 34 <= int(normalized) <= 170
    )


class ListingService:
    def __init__(
        self,
        gateway,
        storage: Storage,
        telemetry,
        context_builder,
        budget: DailyBudget | None = None,
        budget_reserve_usd: float = 0,
        max_output_tokens: int = 500,
        cache=None,
        cache_enabled: bool = True,
        template_version: str = "listing-template-v1",
        schema_version: str = "ListingResult@1",
        ai_enabled: bool = True,
    ):
        self.gateway = gateway
        self.storage = storage
        self.telemetry = telemetry
        self.context_builder = context_builder
        self.budget = budget
        self.budget_reserve_usd = budget_reserve_usd
        self.max_output_tokens = max_output_tokens
        self.cache = cache
        self.cache_enabled = cache_enabled
        self.template_version = template_version
        self.schema_version = schema_version
        self.ai_enabled = ai_enabled

    async def create_listing(
        self,
        listing: ListingInput,
        request_id: str | None = None,
        bypass_cache: bool = False,
    ) -> ListingResult:
        request_id = request_id or new_request_id()
        started = time.perf_counter()
        self.telemetry.emit(request_id, "service", "create_listing.start", "started")
        if not self.ai_enabled:
            raise ProviderError("not_implemented", "AI-функція вимкнена конфігурацією", False)

        cache_key = None
        if self.cache and self.cache_enabled:
            photo_hashes = [
                hashlib.sha256(photo.data_uri.encode("utf-8")).hexdigest()
                for photo in listing.photos
            ]
            parameters = listing.model_dump(exclude={"photos"})
            parameters["photo_sha256"] = photo_hashes
            cache_key = self.cache.make_key(
                "local",
                getattr(self.gateway.provider, "model", "unknown"),
                self.template_version,
                self.schema_version,
                parameters,
            )
            if bypass_cache:
                self.cache.bypass(cache_key)
            else:
                cached = self.cache.get(cache_key)
                if cached:
                    result = ListingResult.model_validate(cached)
                    result = result.model_copy(update={"provider_kind": "cache"})
                    self.telemetry.emit(
                        request_id,
                        "cache",
                        "listing",
                        "hit",
                        cached=True,
                        cache_hit=True,
                    )
                    self.storage.save(
                        StoredRequest(
                            request_id=request_id,
                            input=listing.model_copy(update={"free_text": "", "photos": []}),
                            status="completed",
                            result=result,
                            original_result=result,
                        )
                    )
                    return result

        combined_text = f"{listing.brand} {listing.free_text}"
        if (
            PHONE_PATTERN.search(combined_text)
            or EMAIL_PATTERN.search(combined_text)
            or ADDRESS_PATTERN.search(combined_text)
        ):
            self.telemetry.emit(request_id, "service", "pii_filter", "blocked", error_kind="pii_detected")
            raise ProviderError("pii_detected", "Видаліть телефон і електронну адресу з опису", False)
        if RESTRICTED_ITEM_PATTERN.search(listing.free_text):
            self.telemetry.emit(request_id, "service", "category_filter", "blocked", error_kind="restricted_item")
            raise ProviderError(
                "restricted_item",
                "Цю категорію не можна автоматично перетворити на оголошення",
                False,
            )

        try:
            request = self.context_builder.build(
                request_id,
                listing,
                self.max_output_tokens,
            )
            if self.budget and self.budget_reserve_usd:
                self.budget.reserve(request_id, self.budget_reserve_usd)
        except ProviderError as error:
            self.telemetry.emit(
                request_id,
                "service",
                "prepare_request",
                "failed",
                error_kind=error.kind,
            )
            raise

        total_cost = 0.0
        total_input_tokens = 0
        total_output_tokens = 0
        attempts = 0
        try:
            for attempt in range(2):
                attempts = attempt + 1
                try:
                    provider_response: ProviderResponse = await self.gateway.generate(request)
                    total_cost += provider_response.usage.cost_usd
                    total_input_tokens += provider_response.usage.input_tokens
                    total_output_tokens += provider_response.usage.output_tokens
                    result = self._complete_known_fields(listing, provider_response.result)
                    provider_kind = (
                        "mock" if provider_response.provider == "mock"
                        else "recorded" if provider_response.provider == "recorded"
                        else "fallback" if provider_response.provider == "fallback"
                        else "main"
                    )
                    unknown_attributes = [
                        field
                        for field in ("type", "brand", "size", "color", "condition")
                        if getattr(result.attributes, field) is None
                    ]
                    missing = [f"attributes.{field}" for field in unknown_attributes]
                    if missing:
                        missing.insert(0, "Підтвердіть відсутні атрибути перед публікацією")
                    result = result.model_copy(update={
                        "provider_kind": provider_kind,
                        "model": provider_response.model,
                        "checks": ["price_city_match", "pii_filter", "schema_validation", "content_checks"],
                        "missing": missing,
                        "sources": [item["source"] for item in request.context_manifest],
                    })
                    self._validate_content(listing, result)
                except ProviderError as error:
                    if error.usage:
                        total_cost += error.usage.cost_usd
                        total_input_tokens += error.usage.input_tokens
                        total_output_tokens += error.usage.output_tokens
                    self.telemetry.emit(
                        request_id,
                        "provider",
                        "generate",
                        "invalid_output" if error.kind == "invalid_output" else "failed",
                        provider=getattr(self.gateway.provider, "name", "unknown"),
                        template_version=request.template_version,
                        context=request.context_manifest,
                        attempt=attempts,
                        error_kind=error.kind,
                        validation_issues=error.repair_hint if error.kind == "invalid_output" else None,
                        input_tokens=total_input_tokens,
                        output_tokens=total_output_tokens,
                        cost_usd=round(total_cost, 8),
                    )
                    if error.kind != "invalid_output" or attempt == 1:
                        if error.kind == "invalid_output":
                            error.message = "Не вдалося створити перевірене оголошення після одного повтору"
                            error.repair_hint = None
                        raise error
                    request = request.model_copy(update={"repair_hint": error.repair_hint})
                    continue

                self._store_safe_result(request_id, listing, result)
                if cache_key:
                    self.cache.set(cache_key, result.model_dump())
                    self.telemetry.emit(request_id, "cache", "listing", "miss", cached=False, cache_hit=False)
                if self.budget and self.budget_reserve_usd:
                    self.budget.settle(request_id, total_cost)
                self.telemetry.emit(
                    request_id,
                    "provider",
                    "generate",
                    "completed",
                    provider=provider_response.provider,
                    model=provider_response.model,
                    model_version=provider_response.model_version,
                    template_version=request.template_version,
                    context=request.context_manifest,
                    attempts=attempts,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    cost_usd=round(total_cost, 8),
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                )
                self.telemetry.emit(request_id, "service", "create_listing", "completed")
                return result
        except ProviderError as error:
            if (
                self.budget
                and self.budget_reserve_usd
                and total_cost
                and error.kind == "invalid_output"
            ):
                self.budget.settle(request_id, total_cost)
            self._store_failure(request_id, listing, error.kind)
            self.telemetry.emit(
                request_id,
                "service",
                "create_listing",
                "failed",
                error_kind=error.kind,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
            raise

        raise RuntimeError("Listing generation exited without a result")

    def _complete_known_fields(self, listing: ListingInput, result: ListingResult) -> ListingResult:
        required_warnings = []
        if listing.brand and len(listing.brand) > 40:
            required_warnings.append("Перевірте довгу назву бренду перед публікацією.")
        if listing.size and not _known_size(listing.size):
            required_warnings.append("Нестандартний розмір потребує перевірки продавцем.")

        warnings = list(result.warnings[: max(0, 10 - len(required_warnings))])
        for warning in required_warnings:
            if not any(warning.casefold() in item.casefold() for item in warnings):
                warnings.append(warning)

        attributes = result.attributes.model_copy(
            update={
                "brand": listing.brand or None,
                "size": listing.size or None,
                "condition": listing.condition,
            }
        )
        return result.model_copy(
            update={
                "attributes": attributes,
                "price_uah": listing.price_uah,
                "city": listing.city,
                "warnings": warnings,
            }
        )

    def _validate_content(self, listing: ListingInput, result: ListingResult) -> None:
        issues = []
        if result.price_uah != listing.price_uah:
            issues.append("price_mismatch")
        if result.city != listing.city:
            issues.append("city_mismatch")

        expected = {
            "brand": listing.brand or None,
            "size": listing.size or None,
            "condition": listing.condition,
        }
        for field, expected_value in expected.items():
            if getattr(result.attributes, field) != expected_value:
                issues.append(f"{field}_mismatch")
        if listing.size and not _known_size(listing.size):
            if not any("розмір" in warning.casefold() or "size" in warning.casefold() for warning in result.warnings):
                issues.append("unsupported_size_without_warning")

        listing_text = "\n".join(
            [
                result.title,
                result.description,
                *result.warnings,
                *(value for value in result.attributes.model_dump().values() if value),
            ]
        )
        if PHONE_PATTERN.search(listing_text) or EMAIL_PATTERN.search(listing_text):
            issues.append("pii_in_output")
        if URL_PATTERN.search(listing_text):
            issues.append("url_in_output")

        allowed_numbers = {str(listing.price_uah)}
        allowed_numbers.update(NUMBER_PATTERN.findall(listing.size))
        allowed_numbers.update(NUMBER_PATTERN.findall(listing.brand))
        allowed_numbers.update(NUMBER_PATTERN.findall(listing.free_text))
        for number in NUMBER_PATTERN.findall(listing_text):
            if number not in allowed_numbers:
                issues.append("unsupported_number")
                break

        unknown_attributes = [
            field
            for field in ("type", "brand", "size", "color", "condition")
            if getattr(result.attributes, field) is None
        ]
        if unknown_attributes and not result.warnings:
            issues.append("missing_data_without_warning")

        if issues:
            raise ProviderError(
                "invalid_output",
                "Згенерований результат не пройшов перевірки фактів",
                False,
                repair_hint=", ".join(issues),
            )

    def _store_safe_result(self, request_id: str, listing: ListingInput, result: ListingResult) -> None:
        safe_input = listing.model_copy(update={"free_text": "", "photos": []})
        self.storage.save(
            StoredRequest(
                request_id=request_id,
                input=safe_input,
                status="completed",
                result=result,
                original_result=result,
            )
        )

    def _store_failure(self, request_id: str, listing: ListingInput, error_kind: str) -> None:
        safe_input = listing.model_copy(update={"free_text": "", "photos": []})
        self.storage.save(
            StoredRequest(
                request_id=request_id,
                input=safe_input,
                status="failed",
                error_kind=error_kind,
            )
        )
