import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app.models import ListingResult, ProviderError, ProviderResponse, ProviderUsage
from app.models import ListingInput
from app.providers.base import BaseProvider


class RecordedProvider(BaseProvider):
    name = "recorded"

    def __init__(
        self,
        mode: str,
        recordings_dir: str,
        model: str,
        model_version: str,
        cases_path: str = "eval/cases.json",
        live_provider=None,
    ):
        self.mode = mode
        self.recordings_dir = Path(recordings_dir)
        self.model = model
        self.model_version = model_version
        self.cases_path = Path(cases_path)
        self.live_provider = live_provider
        self.recordings_dir.mkdir(parents=True, exist_ok=True)

    def _key(self, request) -> str:
        identity = {
            "model": self.model,
            "model_version": self.model_version,
            "response_schema": ListingResult.model_json_schema(),
            "template_version": request.template_version,
            "messages": request.messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def generate(self, request):
        if self.mode == "replay":
            return self._replay(request)
        if self.live_provider is None:
            raise ProviderError("provider_unavailable", "Live provider is not configured", False)
        if self.mode == "record":
            self._require_synthetic_eval_case(request)
        response = await self.live_provider.generate(request)
        if self.mode == "record":
            path = self.recordings_dir / f"{self._key(request)}.json"
            payload = {
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "request_hash": path.stem,
                "case_id": request.input.case_id,
                "model": response.model,
                "model_version": response.model_version,
                "template_version": request.template_version,
                "context_manifest": request.context_manifest,
                "result": response.result.model_dump(mode="json"),
                "usage": response.usage.model_dump(mode="json"),
            }
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return response.model_copy(update={"provider": self.name})

    def _require_synthetic_eval_case(self, request) -> None:
        if not request.input.case_id or request.input.photos:
            raise ProviderError(
                "recording_requires_eval_case",
                "Записувати можна лише синтетичні приклади з eval-набору без фото",
                False,
            )
        try:
            cases = json.loads(self.cases_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ProviderError(
                "recording_configuration",
                "Не вдалося перевірити eval-набір для запису",
                False,
            ) from error
        case = next(
            (item for item in cases if item.get("id") == request.input.case_id),
            None,
        )
        if case is None:
            raise ProviderError(
                "recording_requires_eval_case",
                "Записувати можна лише відомі синтетичні eval-приклади",
                False,
            )
        expected = ListingInput.model_validate(case["input"]).model_dump(
            exclude={"photos", "case_id"}
        )
        actual = request.input.model_dump(exclude={"photos", "case_id"})
        if expected != actual:
            raise ProviderError(
                "recording_requires_eval_case",
                "Вхід не збігається з синтетичним eval-прикладом",
                False,
            )

    def _replay(self, request) -> ProviderResponse:
        path = self.recordings_dir / f"{self._key(request)}.json"
        if not path.is_file():
            raise ProviderError(
                "recording_missing",
                "Для цього запиту ще немає записаної відповіді",
                False,
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return ProviderResponse(
                provider=self.name,
                model=data["model"],
                model_version=data["model_version"],
                result=ListingResult.model_validate(data["result"]),
                usage=ProviderUsage.model_validate(data["usage"]),
            )
        except (OSError, KeyError, ValueError) as error:
            raise ProviderError(
                "invalid_recording",
                "Записана відповідь пошкоджена або не відповідає схемі",
                False,
            ) from error
