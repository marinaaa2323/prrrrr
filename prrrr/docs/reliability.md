# Надійність і збої

## Карта залежностей

| Залежність | Відмова | Як код дізнається | Поведінка | Людина бачить | Вид / HTTP | Відтворення |
|---|---|---|---|---|---|---|
| Основний провайдер / мережа | timeout, connection, 5xx | SDK timeout/connection/5xx exceptions | до 2 спроб з jitter backoff, потім mock fallback | Позначка запасного провайдера | timeout 504, provider_unavailable 503 | MOCK_FAILURE_KIND=timeout або unavailable |
| Провайдерний 429 | 429 і Retry-After | RateLimitError / headers | jitter пауза й урахування Retry-After до дедлайну | Ліміт провайдера | rate_limit 429 | MOCK_FAILURE_KIND=rate_limit |
| Власний ліміт користувача | більше 10 запитів за 60 с | ковзне вікно process memory | відхилити без провайдера | Ліміт запитів і Retry-After | user_rate_limit 429 | 11 швидких POST |
| Семафор провайдера | більше 3 одночасних викликів | asyncio.Semaphore | чекати до загального дедлайну | Стан виконання | timeout 504 | навантажувальний тест |
| Денний бюджет | перевищення USD ліміту | транзакція SQLite budget_usage | не викликати провайдера | Денний бюджет вичерпано | budget 429 | знизити BUDGET_DAILY_USD |
| Pydantic та PII-фільтр | некоректне поле/телефон/адреса | RequestValidationError / ProviderError | field errors і збереження draft | Помилка поруч із полем | 422/PII | порожнє місто або телефон |
| Структурована схема | invalid JSON/output | Pydantic ValidationError | один repair attempt | Результат не пройшов перевірки | invalid_output 502 | MOCK_FAILURE_KIND=invalid_json |
| SQLite сховище/кеш | I/O або блокування | sqlite exception/cache miss | сховище — controlled 500/404; кеш пропускається | ID запиту й наступний крок | internal 500/not_found 404 | заблокований або переведений у недоступний файл |
| Браузерна мережа | fetch TypeError | TypeError від fetch | не показувати success, лишити draft | Зʼєднання втрачено | локальний стан | зупинити uvicorn |
| Додатковий верифікатор | поки не підключений | health extra verifier | не змінює поточний контракт | Запланований компонент не викликається | не застосовується | перевірити health |

## Таймаути і межі

- Спроба провайдера: 8 с. Доступні вимірювання ПР15 мають успішні відповіді приблизно 898–4000 мс, тому 8 с не обрізає поширені відповіді і дає ~2x запас.
- Бездіяльність потоку: 5 с. Поточний провайдер синхронний; idle timeout дорівнює очікуванню без наступного фрагмента.
- Загальний дедлайн: 35 с. Передається всім пов'язаним крокам часу.
- SDK має `max_retries=0`.
- Синхронний виклик не має кроків chunk; потокова idle-вимога задокументована для майбутнього streaming-адаптера.

Найгірша модельна транзакція: один repair retry плюс дві нормальні спроби основної моделі плюс один fallback — до 4 звертань до провайдерів. Побічні дії повторюються лише з Idempotency-Key або перевіряють server-side стан.

## Повтори і ліміти

- Повторюються тільки timeout, unavailable, provider_unavailable, rate_limit, mid_stream.
- Не повторюються auth, bad_request, invalid_output, invalid_json, PII, restricted_item, budget, context_budget, validation_error.
- Backoff 0.25 с base, максимум 2 с, jitter 75–125%, Retry-After ніколи не скорочується.
- Конкуренція провайдера: 3.
- Користувацький ліміт: 10 запитів за 60 с для owner `local`.
- Денний бюджет перевіряється окремою SQLite-транзакцією.
- Один нормальний запит — до двох звертань основної моделі; invalid repair — ще одне звернення, fallback — одне.
- Квоти free-tier провайдера залежать від акаунта й перевіряються перед live-демо.

## Запобіжник

3 тимчасові помилки відкривають breaker на 30 с. Після цього half-open дозволяє пробний виклик.

Рахуються timeout, unavailable, provider_unavailable, rate_limit, mid_stream. Не рахуються auth, bad_request, invalid_output, invalid_json, PII і validation/budget.

Стан `closed/open/half_open` доступний у `GET /api/health.extra.breaker` і в журналі без виклику моделі.

## Сходинки погіршення

Прийнятні:

1. Основна модель: provider_kind=main.
2. Кеш: provider_kind=cache, лише точне влучання ключа.
3. Запасний mock: provider_kind=fallback.
4. Даних не вистачає: окреме поле missing і warnings.

Неприйнятне приховування помилки або позначення fallback як основної моделі.

Вимикач AI: `AI_ENABLED=0` повертає `not_implemented/501` до виклику провайдера.

## Єдиний формат помилок

Тіло:

```json
{"error":{"kind":"timeout","message":"...","retryable":true,"request_id":"uuid"}}
```

Кожна помилка має X-Request-ID. Для rate_limit/budget/user_rate_limit передається Retry-After.

Неочікувана помилка перетворюється загальним exception handler на internal/500.

## Кеш

- Кешуються лише успішні ListingResult.
- Ключ SHA-256 охоплює local-owner, модель, template, schema, параметри й хеш кожного фото.
- TTL 300 с у SQLite.
- Помилки не кешуються.
- Повтор UI надсилає `X-Cache-Control: bypass`.
- Зміна входу, моделі, шаблону чи схеми змінює ключ.

## Журнал

JSON Lines приймає лише allowlist полів. Ротація — 2 МБ на файл, три резервні копії.
Журнал не містить повний request, API key, free_text, photos або PII: структура allowlist відсіює unknown fields.

## Результати навмисних сценаріїв

Скрипт `eval/reliability_failures.py` дав результат:

| Сценарій | HTTP / kind | Людина бачить | Request ID |
|---|---|---|---|
| timeout | 504 / timeout | Час очікування провайдера вичерпано | reliability-timeout |
| rate_limit | 429 / rate_limit | Ліміт провайдера; Retry-After 60 | reliability-rate_limit |
| unavailable | 503 / provider_unavailable | Провайдер тимчасово недоступний | reliability-unavailable |
| auth | 502 / auth | Помилка автентифікації; без повтору | reliability-auth |
| mid_stream | 504 / mid_stream | Потокова відповідь перервалася | reliability-mid_stream |

Повний JSON: `eval/runs/reliability-failures.json`.

Порівняння 20 однакових mock-запитів:

- без кешу: 20 provider calls, 0 hits;
- з кешем: 1 provider call, 19 hits;
- перший запит ≈33.5 мс; cache hits приблизно 0.35–0.47 мс.

Повний JSON: `eval/runs/cache-compare.json`. Аналіз журналу: `eval/analyze.py`.
