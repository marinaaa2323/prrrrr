# Архітектура DressListing AI

## Рівень контексту

```mermaid
flowchart LR
  Seller[Продавець одягу] -->|HTTPS: фото, поля, підтвердження| WebUI[Web UI\nз'явилось у ПР13]
  WebUI -->|HTTP JSON| API[DressListing API\nз'явилось у ПР13]
  API -->|синхронний provider contract| LLM[LLM провайдер\nmock зараз, реальний у ПР14]
  API --> Storage[(SQLite\nз'явилось у ПР13)]
  API --> Telemetry[(JSON log\nз'явилось у ПР13)]
  Seller -->|фінальне рішення| Human[Ручне підтвердження\nзавжди людина]
```

Протоколи: браузер — API через HTTP/JSON; API — провайдер через асинхронний Python-контракт і майбутній HTTPS/structured output; storage — SQLite через модуль репозиторію.

## Рівень контейнерів

```mermaid
flowchart TB
  subgraph Browser[Інтерфейс]
    UI[index.html + fetch JS\nзараз]
  end

  subgraph Server[Сервер FastAPI]
    Main[main.py\nконтролери, health, помилки\nзараз]
    Service[service.py\nPII-фільтр, збереження\nзараз]
    Orchestration[orchestration.py\nзаготовка ПР16]
    Gateway[gateway.py\nабстракція провайдера\nзараз]
    Models[models.py\nмежа валідації\nзараз]
    Storage[storage.py\nSQLite / InMemory\nзараз]
  end

  subgraph Providers[Шар провайдерів]
    Mock[mock.py\nдетерміновано + збій\nзараз]
    OpenAI[openai_compat.py\nне реалізовано\nПР14]
  end

  UI -->|POST /api/listings| Main
  Main --> Models
  Main --> Service
  Service --> Orchestration
  Orchestration --> Gateway
  Gateway --> Mock
  Gateway -.-> OpenAI
  Service --> Storage
  Main --> Telemetry[(JSON лог)]
  Service --> Telemetry
```

## Межа модель / код / людина

| Крок | Виконавець | Реалізація зараз |
|---|---|---|
| Валідація фото й полів | Код | `main.py`, Pydantic-моделі |
| Видалення PII до провайдера | Код | `service.py`, regex-фільтр |
| Витяг атрибутів із фото | Модель | Заготовка ПР15; mock у ПР13 |
| Підтвердження атрибутів | Людина | Інтерфейс фактично ще не редагує атрибути; ПР16 |
| Нормалізація й перевірка даних | Код | Заготовка `orchestration.py`, ПР16 |
| Складання тексту | Модель | Mock повертає детермінований текст; реальний провайдер ПР14 |
| Перевірка фактів і галюцинацій | Додаткова модель | Не завантажено; ПР16 |
| Фінальна публікація | Людина | Позамість межі майбутнього UI |

## Структура папок сервера

- `app/main.py` — контролери, health, єдині помилки.
- `app/models.py` — моделі входу, виходу, помилок, провайдера й сховища.
- `app/service.py` — прикладний сценарій і PII-фільтр.
- `app/orchestration.py` — зарезервоване зведення моделі-коду для ПР16.
- `app/gateway.py` — єдина абстракція провайдера.
- `app/providers/base.py` — Python-контракт провайдера.
- `app/providers/mock.py` — детермінований mock і симуляція збоїв.
- `app/providers/openai_compat.py` — заглушка реального провайдера.
- `app/storage.py` — SQLite і тимчасове пам’яткове сховище.
- `app/settings.py` — єдине читання й перевірка конфігурації.
- `app/telemetry.py` — JSON-журнал із request_id.
- `app/static/` — браузерний інтерфейс.
- `tests/` — API, прикладний сервіс і збій провайдера.
