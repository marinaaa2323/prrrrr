import asyncio
import random
import time

from app.models import ProviderError, ProviderRequest, ProviderResponse
from app.reliability import CircuitBreaker


class ProviderGateway:
    def __init__(
        self,
        provider,
        fallback=None,
        breaker=None,
        telemetry=None,
        retry_attempts=2,
        retry_base_s=0.25,
        retry_max_s=2.0,
        attempt_timeout_s=8.0,
        idle_timeout_s=5.0,
        total_timeout_s=35.0,
        concurrency=3,
    ):
        self.provider = provider
        self.fallback = fallback
        self.breaker = breaker or CircuitBreaker()
        self.telemetry = telemetry
        self.retry_attempts = retry_attempts
        self.retry_base_s = retry_base_s
        self.retry_max_s = retry_max_s
        self.attempt_timeout_s = attempt_timeout_s
        self.idle_timeout_s = idle_timeout_s
        self.total_timeout_s = total_timeout_s
        self.semaphore = asyncio.Semaphore(concurrency)

    def snapshot(self):
        return self.breaker.snapshot()

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        deadline = time.monotonic() + self.total_timeout_s
        max_attempts = 1 if request.repair_hint else self.retry_attempts
        transient = {"timeout", "unavailable", "provider_unavailable", "rate_limit", "mid_stream"}
        last_error = None

        if not self.breaker.allow_request():
            error = ProviderError(
                "provider_unavailable",
                "Запобіжник провайдера відкритий; тимчасова модель не викликається",
                True,
            )
            self._emit(request.request_id, 0, "provider", "failed", error.kind)
            raise error

        async with self.semaphore:
            for attempt in range(1, max_attempts + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    error = ProviderError("timeout", "Загальний дедлайн запиту вичерпано", True)
                    self._emit(request.request_id, attempt, "provider", "failed", error.kind)
                    raise error

                try:
                    response = await asyncio.wait_for(
                        self.provider.generate(request),
                        timeout=min(self.attempt_timeout_s, remaining),
                    )
                    self.breaker.record_success()
                    self._emit(
                        request.request_id,
                        attempt,
                        "provider",
                        "completed",
                        None,
                        provider=getattr(self.provider, "name", "unknown"),
                        model=getattr(response, "model", getattr(self.provider, "model", "unknown")),
                    )
                    return response
                except asyncio.TimeoutError as error:
                    last_error = ProviderError("timeout", "Час очікування провайдера вичерпано", True)
                except ProviderError as error:
                    last_error = error
                except Exception as error:
                    last_error = ProviderError("internal", "Несподівана помилка провайдера", True)

                self.breaker.record_failure(last_error.kind)
                self._emit(
                    request.request_id,
                    attempt,
                    "provider",
                    "failed",
                    last_error.kind,
                    provider=getattr(self.provider, "name", "unknown"),
                )

                if last_error.kind not in transient or attempt >= max_attempts:
                    break

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                delay = min(
                    self.retry_max_s,
                    self.retry_base_s * (2 ** (attempt - 1)) * (0.75 + random.random() * 0.5),
                )
                if last_error.retry_after:
                    delay = max(delay, float(last_error.retry_after))
                await asyncio.sleep(min(delay, max(0, remaining)))

        if last_error and last_error.kind in transient and self.fallback:
            try:
                fallback_response = await asyncio.wait_for(
                    self.fallback.generate(request),
                    timeout=min(self.attempt_timeout_s, max(0, deadline - time.monotonic())),
                )
                fallback_response = fallback_response.model_copy(update={
                    "provider": "fallback",
                    "result": fallback_response.result.model_copy(update={"provider_kind": "fallback"}),
                })
                self._emit(
                    request.request_id,
                    max_attempts + 1,
                    "fallback",
                    "completed",
                    None,
                    provider=getattr(self.fallback, "name", "fallback"),
                    fallback=True,
                )
                return fallback_response
            except ProviderError as fallback_error:
                last_error = fallback_error
            except asyncio.TimeoutError:
                last_error = ProviderError("timeout", "Запасний провайдер не відповів вчасно", True)
            except Exception:
                last_error = ProviderError("internal", "Несподівана помилка запасного провайдера", True)

        raise last_error or ProviderError("internal", "Провайдер не повернув відповідь", True)

    def _emit(self, request_id, attempt, operation, status, kind, **details):
        if self.telemetry:
            self.telemetry.emit(
                request_id,
                "provider",
                operation,
                status,
                attempt=attempt,
                error_kind=kind,
                duration_ms=None,
                **details,
            )
