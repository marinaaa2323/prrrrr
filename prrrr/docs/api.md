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
  "free_text": "Сірий піджак"
}
```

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
- `503` — провайдер недоступний або invalid JSON;
- `504` — timeout або mid_stream;
- `501` — реальний провайдер не реалізовано.

Тривалу операцію фонова система не запускає. Якщо P16-додатковий верифікатор збільшить час до >10 с, проєкт може перейти на `202` + статусний маршрут; цього наразі не контрактовано як основний сценарій.

## Контракт провайдера

```python
async def generate(request: ProviderRequest) -> ProviderResponse
```

Вхід містить `request_id` та `ListingInput`. Провайдер може повернути `ProviderResponse`, але збої кидають `ProviderError` із kind, message і retryable. Справжня реалізація має повернути `ListingResult`, перевірений `Pydantic`.

## Структурований вихід

`ListingResult` містить `title`, `description`, `attributes`, `price_uah`, `city` і `warnings`. Модельне значення перевіряється Pydantic: обмежені розміри, ціна, місто й довжина тексту. Підставний провайдер може цю схему реалізувати з усіх полів input і детерміновано відтворювати дані.
