# API-контракт

## Синхронний маршрут

Основний сценарій синхронний: клієнт надсилає запит і чекає структурованої відповіді. Тайм-аут провайдера — `LLM_TIMEOUT_S`.

### `POST /api/listings`

Запит:

```json
{
  "photo_count": 2,
  "brand": "Mango",
  "size": "M",
  "condition": "як нове",
  "price_uah": 1200,
  "city": "Львів",
  "style": "короткий",
  "free_text": "Сірий піджак",
  "photos": [
    {"data_uri": "data:image/jpeg;base64,..."}
  ]
}
```

`photos` — 1–4 фото JPEG/PNG/WebP до 10 МБ кожне; `photo_count` має збігатися. Data URI передаються провайдеру, але не записуються у SQLite, лог або recordings. Для text-only eval поле можна опустити.

Успішна відповідь `200`:

```json
{
  "title": "Одяг, Mango, розмір M",
  "description": "Одяг, Mango, розмір M. Стан — як нове.",
  "attributes": {
    "type": "одяг",
    "brand": "Mango",
    "size": "M",
    "color": "сірий",
    "condition": "як нове"
  },
  "price_uah": 1200,
  "city": "Львів",
  "warnings": []
}
```

Кожна успішна або помилкова відповідь містить заголовок `X-Request-ID`. Він повинен дорівнювати `request_id` у журналі й помилці.

### `GET /api/listings/{request_id}`

- `200`: запис запиту зі статусом і результатом;
- `404`: єдина помилка `not_found`.

API зараз локальний single-user прототип без автентифікації та owner_id. Не виставляти його в публічну мережу й не використовувати для кількох продавців до реалізації ізоляції власника.

### Підтримка повного UI-сценарію

- `GET /api/ui-config` повертає межі та перелики, отримані з Pydantic-моделі `ListingInput`.
- `POST /api/listings` приймає необов'язковий заголовок `Idempotency-Key`; повтор із тим самим ключем повертає той самий збережений результат.
- `PATCH /api/listings/{request_id}` перевіряє правлену назву й опис і зберігає оригінал окремо.
- `POST /api/listings/{request_id}/confirm` повторно повертає той самий підтверджений запис.
- Успішний `ListingResult` містить `provider_kind`, `model`, `checks`, `missing` і `sources` для відображення походження й невпевненості.

### `GET /api/health`

Не викликає провайдера й не повертає ключі:

```json
{
  "status": "ok",
  "version": "test",
  "provider": "mock",
  "model": "mock-listing-v1",
  "mode": "mock",
  "storage": "ok",
  "extra": {"index": "not_loaded", "verifier": "planned_for_pr16"},
  "uptime_s": 12
}
```

## Єдиний формат помилки

```json
{
  "error": {
    "kind": "timeout",
    "message": "Провайдер не відповів у встановлений час",
    "retryable": true,
    "request_id": "uuid"
  }
}
```

Статуси:

- `400` — некоректний запит;
- `404` — запис не знайдено;
- `409` — конфлікт стану;
- `422` — Pydantic validation або PII;
- `429` — ліміт провайдера;
- `429` — денний бюджет вичерпано (`budget`);
- `503` — провайдер недоступний або записана відповідь відсутня;
- `504` — timeout або mid_stream;
- `502` — provider schema error, auth/provider bad request або результат не пройшов перевірки після одного повтору;
- `413` — зібраний контекст перевищив бюджет.

Тривалу операцію фонова система не запускає. Якщо P16-додатковий верифікатор збільшить час до >10 с, проєкт може перейти на `202` + статусний маршрут; цього наразі не контрактовано як основний сценарій.

## Контракт провайдера

```python
async def generate(request: ProviderRequest) -> ProviderResponse
```

Вхід містить `request_id`, `ListingInput`, повідомлення, версію шаблону та manifest контексту. Провайдер повертає `ProviderResponse` із валідованим `ListingResult` та usage. Збої SDK перетворюються на `ProviderError` без тексту винятку чи секретів.

## Структурований вихід

`ListingResult` містить `title`, `description`, `attributes`, `price_uah`, `city` і `warnings`. Одна Pydantic-модель породжує strict JSON Schema та перевіряє відповідь; усі поля обов'язкові, невідомі атрибути — `null`. Код додатково перевіряє price/city, brand/size/condition, цифри, URL і PII. Невалідний результат спричиняє один repair attempt і далі контрольований `invalid_output`/502. Raw-текст відповіді не журналюється, не зберігається й не показується.
