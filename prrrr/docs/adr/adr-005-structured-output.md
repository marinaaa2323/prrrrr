# ADR-005: Строгий структурований вихід

- **Контекст:** Основний сценарій має повертати перевірювану структуру та дозволяти явно показати невідомі атрибути.
- **Рішення:** `ListingResult` є єдиною Pydantic-моделлю відповіді; `ConfigDict(extra="forbid")`, кожне поле обов'язкове, невідомі текстові атрибути мають тип `string | null`. Її `model_json_schema()` передається через `response_format.type=json_schema`, `strict=true`; відповідь повторно перевіряється через `model_validate_json`. Це відповідає [прикладу Google Gemini OpenAI compatibility structured output](https://ai.google.dev/gemini-api/docs/openai#structured-output).
- **Наслідки:** Провайдер має підтримувати JSON Schema strict. Не підтриманий формат — контрольована provider error, не неперевірений JSON-об'єкт. Дані null мають супроводжуватися `warnings`.
