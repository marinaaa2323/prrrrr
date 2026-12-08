# Архітектура DressListing AI

## Рівень контексту

```mermaid
flowchart LR
  Seller[Продавець одягу] -->|HTTPS: фото, поля, підтвердження| WebUI[Web UI\nз'явилось у ПР13]
  WebUI -->|HTTP JSON| API[DressListing API\nз'явилось у ПР13]
  API -->|синхронний provider contract| LLM[LLM провайдер\nmock / Gemini-compatible / recorded]
  API --> Storage[(SQLite\nз'явилось у ПР13)]
  API --> Telemetry[(JSON log\nз'явилось у ПР13)]
  Seller -->|фінальне рішення| Human[Ручне підтвердження\nзавжди людина]
```

Протоколи: браузер — API через HTTP/JSON; сервер — провайдер через async Python contract, який виконує HTTPS/JSON через OpenAI SDK; storage — SQLite через модуль репозиторію.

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
    Prompting[prompting.py\nlayered context + prompt v1\nзараз]
    Gateway[gateway.py\nабстракція провайдера\nзараз]
    Models[models.py\nмежа валідації\nзараз]
    Storage[storage.py\nSQLite / InMemory\nзараз]
  end

  subgraph Providers[Шар провайдерів]
    Mock[mock.py\nдетерміновано + збій\nзараз]
    OpenAI[openai_compat.py\nGemini/OpenAI SDK\nзараз]
    Recorded[recorded.py\nreplay/record\nзараз]
  end

  UI -->|POST /api/listings| Main
  Main --> Models
  Main --> Service
  Service --> Prompting
  Orchestration -.-> Prompting
  Prompting --> Gateway
  Gateway --> Mock
  Gateway --> OpenAI
  Gateway --> Recorded
  Service --> Storage
  Main --> Telemetry[(JSON лог)]
  Service --> Telemetry
```

## Межа модель / код / людина

| Крок | Виконавець | Реалізація зараз |
|---|---|---|
| Валідація фото й полів | Код | `main.py`, Pydantic-моделі |
| Видалення PII до провайдера | Код | `service.py`, regex-фільтр |
| Витяг атрибутів із фото | Модель | Gemini/OpenAI-compatible adapter; фото передаються як data URI |
| Підтвердження атрибутів | Людина | Інтерфейс фактично ще не редагує атрибути; ПР16 |
| Нормалізація й перевірка даних | Код | Заготовка `orchestration.py`, ПР16 |
| Складання тексту | Модель | Реальний adapter готовий; live-запуск очікує ключ |
| Перевірка фактів і галюцинацій | Додаткова модель | Не завантажено; ПР16 |
| Фінальна публікація | Людина | Позамість межі майбутнього UI |

## Структура папок сервера

- `app/main.py` — контролери, health, єдині помилки.
- `app/models.py` — моделі входу, виходу, помилок, провайдера й сховища.
- `app/service.py` — прикладний сценарій і PII-фільтр.
- `app/orchestration.py` — зарезервоване місце для додаткового верифікатора ПР16.
- `app/prompting.py` — versioned template, контекст зі сховища, роздільник недовіреного тексту й token budget.
- `app/gateway.py` — єдина абстракція провайдера.
- `app/providers/base.py` — Python-контракт провайдера.
- `app/providers/mock.py` — детермінований mock і симуляція збоїв.
- `app/providers/openai_compat.py` — SDK-адаптер із strict JSON Schema та класифікацією помилок.
- `app/providers/recorded.py` — ізольований replay/record для синтетичних eval-кейсів.
- `app/budget.py` — денний бюджет із резервацією максимальної вартості двох спроб.
- `app/storage.py` — SQLite і тимчасове пам’яткове сховище.
- `app/settings.py` — єдине читання й перевірка конфігурації.
- `app/telemetry.py` — JSON-журнал із request_id.
- `app/static/` — браузерний інтерфейс.
- `tests/` — API, прикладний сервіс і збій провайдера.
