import asyncio
import random

from app.models import ListingAttributes, ListingResult, ProviderResponse, ProviderUsage
from app.providers.base import BaseProvider
from app.models import ProviderError


class MockProvider(BaseProvider):
    name = "mock"

    def __init__(self, model: str, delay_ms: int = 100, failure_rate: float = 0,
                 failure_kind: str = "unavailable"):
        self.model = model
        self.delay_ms = delay_ms
        self.failure_rate = failure_rate
        self.failure_kind = failure_kind

    async def generate(self, request):
        await asyncio.sleep(self.delay_ms / 1000)
        if random.random() < self.failure_rate:
            raise self._failure()

        data = request.input
        if data.case_id == "x01":
            raise ProviderError(
                "unavailable",
                "Негативний кейс PII відхилено до виклику провайдера",
                False,
            )

        brand = data.brand or None
        size = data.size or None
        text = data.free_text.lower()
        item_type = (
            "плаття"
            if "плаття" in text
            else "дитяча куртка"
            if "дитяч" in text and "куртка" in text
            else "куртка"
            if "куртка" in text
            else "піджак"
            if "піджак" in text
            else "одяг"
        )

        if data.photo_quality == "blurry_dark":
            color = None
            size = None
            warnings = ["Колір і розмір позначено невідомими через низьку якість фото"]
        else:
            color = "сірий" if "сірий" in data.free_text.lower() else None
            warnings = [] if color else ["Колір не вказаний у наданих даних"]
        if size and size.casefold() not in {
            "xxs", "xs", "s", "m", "l", "xl", "xxl", "2xl", "3xl",
            "one size", "універсальний",
        } and not (size.isdigit() and 34 <= int(size) <= 170):
            warnings.append("Розмір потребує підтвердження продавця")

        title_parts = [item_type.capitalize()]
        if brand:
            title_parts.append(brand)
        if size:
            title_parts.append(f"розмір {size}")
        title = ", ".join(title_parts)[:90]

        description = (
            f"{title}. Стан — {data.condition}. "
            f"Ціна — {data.price_uah} грн. Місто — {data.city}."
        )[:250]
        if len(description) < 20:
            description = (description + " Деталі перевірені продавцем.")[:250]

        result = ListingResult(
            title=title,
            description=description,
            attributes=ListingAttributes(
                type=item_type,
                brand=brand,
                size=size,
                color=color,
                condition=data.condition,
            ),
            price_uah=data.price_uah,
            city=data.city,
            warnings=warnings,
        )
        return ProviderResponse(
            provider=self.name,
            model=self.model,
            model_version=self.model,
            result=result,
            usage=ProviderUsage(
                input_tokens=0,
                output_tokens=0,
                cost_usd=0,
                elapsed_ms=self.delay_ms,
                ttft_ms=None,
            ),
        )

    def _failure(self) -> ProviderError:
        mapping = {
            "timeout": ("timeout", "Провайдер не відповів у встановлений час", True),
            "rate_limit": ("rate_limit", "Досягнуто ліміт провайдера", True),
            "unavailable": ("provider_unavailable", "Провайдер тимчасово недоступний", True),
            "invalid_json": ("invalid_output", "Провайдер повернув неструктурований результат", False),
            "mid_stream": ("mid_stream", "Потокова відповідь перервалася", True),
            "auth": ("auth", "Не вдалося автентифікуватися в провайдера", False),
            "bad_request": ("bad_request", "Провайдер відхилив некоректний запит", False),
        }
        kind, message, retryable = mapping[self.failure_kind]
        return ProviderError(kind, message, retryable)
