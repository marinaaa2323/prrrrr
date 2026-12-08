import json
from dataclasses import dataclass
from pathlib import Path

import tiktoken

from app.models import ListingInput, ListingResult, ProviderError, ProviderRequest
from app.storage import Storage


def estimate_tokens(text: str) -> int:
    try:
        return len(tiktoken.get_encoding("cl100k_base").encode(text))
    except ValueError:
        return max(1, (len(text) + 2) // 3)


def _truncate_to_tokens(text: str, max_tokens: int) -> str:
    if estimate_tokens(text) <= max_tokens:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle]) <= max_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low]


def _escape_delimiters(text: str) -> str:
    return text.replace("<<<", "‹‹‹").replace(">>>", "›››")


@dataclass(frozen=True)
class PromptTemplate:
    version: str
    model_role: str
    temperature: float
    max_tokens: int
    schema: str
    body: str

    @classmethod
    def load(cls, path: str) -> "PromptTemplate":
        content = Path(path).read_text(encoding="utf-8")
        if not content.startswith("---\n"):
            raise ValueError("Prompt template must start with a YAML-style metadata header")
        _, metadata, body = content.split("---", 2)
        values = {}
        for line in metadata.strip().splitlines():
            key, separator, value = line.partition(":")
            if not separator:
                raise ValueError("Invalid prompt template metadata")
            values[key.strip()] = value.strip()
        required = {"version", "model_role", "temperature", "max_tokens", "schema"}
        if not required.issubset(values):
            raise ValueError("Prompt template metadata is incomplete")
        if values["schema"] != "ListingResult@1":
            raise ValueError("Prompt template schema must match ListingResult@1")
        temperature = float(values["temperature"])
        max_tokens = int(values["max_tokens"])
        if not 0 <= temperature <= 2 or max_tokens < 1:
            raise ValueError("Prompt generation parameters are outside supported limits")
        return cls(
            version=values["version"],
            model_role=values["model_role"],
            temperature=temperature,
            max_tokens=max_tokens,
            schema=values["schema"],
            body=body.strip(),
        )

    def render(self, scenario_data: str, listing_data: str, untrusted_text: str) -> str:
        rendered = self.body
        for name, value in {
            "scenario_data": scenario_data,
            "listing_data": listing_data,
            "untrusted_text": _escape_delimiters(untrusted_text),
        }.items():
            rendered = rendered.replace("{{" + name + "}}", value)
        if "{{" in rendered or "}}" in rendered:
            raise ValueError("Prompt template contains an unresolved placeholder")
        return rendered


class PromptContextBuilder:
    def __init__(self, storage: Storage, template: PromptTemplate, max_context_tokens: int):
        self.storage = storage
        self.template = template
        self.max_context_tokens = max_context_tokens

    def build(self, request_id: str, listing: ListingInput, max_output_tokens: int) -> ProviderRequest:
        scenario_version, scenario_content = self.storage.get_scenario_context()
        input_budget = self.max_context_tokens - max_output_tokens
        if input_budget <= 0:
            raise ProviderError("context_budget", "Недостатній бюджет контексту", False)

        scenario_original_tokens = estimate_tokens(scenario_content)
        scenario_content = _truncate_to_tokens(scenario_content, min(600, input_budget // 4))
        listing_fields = listing.model_dump(exclude={"photos", "free_text", "case_id", "photo_quality"})
        listing_fields["photos_attached"] = bool(listing.photos)
        listing_json = json.dumps(listing_fields, ensure_ascii=False, separators=(",", ":"))
        listing_original_tokens = estimate_tokens(listing_json)
        listing_json = _truncate_to_tokens(listing_json, min(400, input_budget // 3))
        untrusted_original_tokens = estimate_tokens(listing.free_text)
        untrusted_text = _truncate_to_tokens(listing.free_text, min(250, input_budget // 4))
        system_content = self.template.render(scenario_content, listing_json, untrusted_text)

        image_tokens = 258 * len(listing.photos)
        schema_tokens = estimate_tokens(
            json.dumps(ListingResult.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
        )
        estimated_input = estimate_tokens(system_content) + image_tokens + schema_tokens
        if estimated_input > input_budget:
            raise ProviderError(
                "context_budget",
                "Фото та текст перевищують дозволений бюджет контексту",
                False,
            )

        content: list[dict[str, object]] = [
            {"type": "text", "text": "Analyze the attached product photos as evidence only."}
        ]
        for photo in listing.photos:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": photo.data_uri, "detail": "low"},
                }
            )

        manifest = [
            {
                "source": "prompt_template",
                "version": self.template.version,
                "estimated_tokens": estimate_tokens(self.template.body),
            },
            {
                "source": "structured_output_schema",
                "version": self.template.schema,
                "estimated_tokens": schema_tokens,
            },
            {
                "source": "scenario_storage",
                "version": scenario_version,
                "estimated_tokens": estimate_tokens(scenario_content),
                "truncated": estimate_tokens(scenario_content) < scenario_original_tokens,
            },
            {
                "source": "listing_fields",
                "version": "listing-input-v1",
                "estimated_tokens": estimate_tokens(listing_json),
                "truncated": estimate_tokens(listing_json) < listing_original_tokens,
            },
            {
                "source": "untrusted_text",
                "version": "delimited-v1",
                "estimated_tokens": estimate_tokens(untrusted_text),
                "truncated": estimate_tokens(untrusted_text) < untrusted_original_tokens,
            },
            {
                "source": "photos",
                "version": "image-data-uri-v1",
                "count": len(listing.photos),
                "size_bytes": [photo.size_bytes for photo in listing.photos],
                "estimated_tokens": image_tokens,
            },
            {
                "source": "output_reserve",
                "version": "configured",
                "tokens": max_output_tokens,
            },
        ]
        messages = [
            {
                "role": "system",
                "content": f"Role: {self.template.model_role}\n\n{system_content}",
            },
            {"role": "user", "content": content},
        ]
        return ProviderRequest(
            request_id=request_id,
            input=listing,
            messages=messages,
            template_version=self.template.version,
            context_manifest=manifest,
            temperature=self.template.temperature,
            max_tokens=min(self.template.max_tokens, max_output_tokens),
        )
