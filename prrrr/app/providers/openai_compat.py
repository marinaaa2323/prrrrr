import asyncio
import time

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import ValidationError

from app.models import ListingResult, ProviderError, ProviderResponse, ProviderUsage
from app.providers.base import BaseProvider


class OpenAICompatProvider(BaseProvider):
    name = "openai_compat"

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str,
        timeout_s: float,
        model_version: str,
        input_price_per_million: float,
        output_price_per_million: float,
    ):
        self.model = model
        self.model_version = model_version
        self.timeout_s = timeout_s
        self.input_price_per_million = input_price_per_million
        self.output_price_per_million = output_price_per_million
        self.client = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout_s,
            max_retries=0,
        )

    async def generate(self, request):
        messages = list(request.messages)
        if request.repair_hint:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "Your previous output failed deterministic validation. "
                        "Return a corrected response matching the schema. "
                        f"Validation issues: {request.repair_hint}"
                    ),
                }
            )

        started = time.perf_counter()
        try:
            response = await asyncio.wait_for(
                self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "listing_result_v1",
                            "strict": True,
                            "schema": ListingResult.model_json_schema(),
                        },
                    },
                ),
                timeout=self.timeout_s,
            )
        except APITimeoutError as error:
            raise ProviderError("timeout", "Час очікування AI-провайдера вичерпано", True) from error
        except RateLimitError as error:
            retry_after = getattr(error, "retry_after", None)
            raise ProviderError(
                "rate_limit",
                "AI-провайдер обмежив частоту запитів",
                True,
                retry_after=retry_after,
            ) from error
        except (APIConnectionError, InternalServerError) as error:
            raise ProviderError("unavailable", "AI-провайдер тимчасово недоступний", True) from error
        except AuthenticationError as error:
            raise ProviderError("auth", "Не вдалося автентифікуватися в AI-провайдера", False) from error
        except BadRequestError as error:
            raise ProviderError("bad_request", "AI-провайдер відхилив формат запиту", False) from error
        except asyncio.TimeoutError as error:
            raise ProviderError("timeout", "Час очікування AI-провайдера вичерпано", True) from error
        except APIStatusError as error:
            if error.status_code >= 500:
                raise ProviderError("unavailable", "AI-провайдер тимчасово недоступний", True) from error
            raise ProviderError("bad_request", "AI-провайдер відхилив запит", False) from error

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        usage = response.usage
        input_tokens = usage.prompt_tokens if usage else 0
        output_tokens = usage.completion_tokens if usage else 0
        provider_usage = ProviderUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=(
                input_tokens * self.input_price_per_million
                + output_tokens * self.output_price_per_million
            ) / 1_000_000,
            elapsed_ms=elapsed_ms,
            ttft_ms=None,
        )
        if not response.choices:
            raise ProviderError(
                "invalid_output",
                "AI-провайдер повернув порожній результат",
                False,
                repair_hint="Потрібна відповідь за схемою ListingResult@1.",
                usage=provider_usage,
            )
        raw = response.choices[0].message.content
        if not raw:
            raise ProviderError(
                "invalid_output",
                "AI-провайдер повернув порожній результат",
                False,
                repair_hint="Потрібен непорожній JSON за схемою ListingResult@1.",
                usage=provider_usage,
            )

        try:
            result = ListingResult.model_validate_json(raw)
        except (ValidationError, ValueError) as error:
            issues = []
            if isinstance(error, ValidationError):
                issues = [
                    f"{'.'.join(str(part) for part in item['loc'])}:{item['type']}"
                    for item in error.errors()[:8]
                ]
            hint = "; ".join(issues) or "Відповідь не є валідним JSON ListingResult@1"
            raise ProviderError(
                "invalid_output",
                "AI-провайдер повернув результат, який не відповідає схемі",
                False,
                repair_hint=hint,
                usage=provider_usage,
            ) from error

        return ProviderResponse(
            provider=self.name,
            model=response.model or self.model,
            model_version=self.model_version,
            result=result,
            usage=provider_usage,
        )
