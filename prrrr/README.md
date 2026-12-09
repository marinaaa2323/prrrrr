# AI-помічник для створення оголошень про продаж одягу

Навчальний проєкт: допомогти продавцю одягу отримати готове й правдиве оголошення за 2 хвилини на основі фотографій і коротких фактів.

## Структура
- `docs/passport.md` — паспорт проєкту;
- `docs/backlog.md` — backlog етапів ПР14–ПР20;
- `eval/cases.json` — 9 прикладів для перевірки;
- `AI_USAGE.md` — фіксація використання ШІ під час постановки.
- `app/` — сервер, сховище, провайдери та інтерфейс;
- `tests/` — тестові сценарії каркаса;
- `docs/architecture.md` — контекст і контейнери;
- `docs/api.md` — HTTP і провайдерські контракти;
- `docs/adr/` — записи рішень.
- `docs/ui-states.md` — всі UI-стани, способи перевірки й знімки.
- `docs/adr/adr-008-ui.md` — рішення про технологію статичного UI.
- `docs/reliability.md` — карта збоїв, таймаути, повтори, ліміти, breaker, кеш і результати навмисних сценаріїв.

## Запуск з чистого клону

```bash
copy .env.example .env
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Linux/macOS замість `copy` використайте `cp .env.example .env`.

Відкрийте <http://127.0.0.1:8000/> для інтерфейсу, health — <http://127.0.0.1:8000/api/health>, API-документація — <http://127.0.0.1:8000/docs>.

Повний користувацький сценарій описано в [docs/ui-states.md](docs/ui-states.md): порожній екран, локальна й серверна 422-валідація, стан виконання/скасування, структура результату, походження й даних не вистачає, редагування з збереженням оригіналу, ідемпотентне підтвердження та відновлення після перезавантаження. Межі введення UI читає з `GET /api/ui-config`, а не з окремо роздвоєного словника.

Підставний провайдер увімкнений у зразку. Для реальної моделі відредагуйте **локальний** `.env` (ніколи не вставляйте ключ у репозиторій або чат):

```dotenv
LLM_PROVIDER=openai_compat
LLM_MODEL=gemini-3.5-flash-lite
LLM_MODEL_VERSION=gemini-3.5-flash-lite
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=<ваш ключ Gemini API>
```

Для Ollama/LM Studio змініть `LLM_BASE_URL`, `LLM_MODEL` і ключ на параметри локального сервера. Health не викликає модель і не повертає ключ. Денний бюджет за замовчуванням — $1; ціни можна задати у `.env`.

Щоб відтворити збій mock, встановіть `MOCK_FAILURE_RATE=1` і `MOCK_FAILURE_KIND=timeout`, потім перезапустіть сервер.

### Офлайн-демо, якщо вичерпано квоту Gemini

Цей режим не викликає AI й показує детерміновану mock-відповідь. Інтерфейс позначає його як офлайн-демо. У PowerShell запустіть окремий сервер:

```powershell
$env:LLM_PROVIDER='mock'
$env:LLM_MODEL='mock-listing-v1'
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

Відкрийте <http://127.0.0.1:8002/>. Щоб повернутися до Gemini, зупиніть цей сервер і запустіть звичайний: він читає провайдера з локального `.env`. Реальний режим запрацює знову після відновлення квоти або налаштування billing у Google AI Studio.

## Тести

```bash
python -m pytest -q
```

Offline smoke-run eval-набору (mock, без мережі):

```bash
python -m eval.run --k 1 --label mock-smoke --out eval/runs/mock-smoke.json
```

Live eval із явним дозволом на мережеві й оплачувані виклики:

```bash
python -m eval.run --live --k 3 --label live-gemini-3.5-flash-lite --out eval/runs/live-gemini-3.5-flash-lite.json
```

Для запису справжніх відповідей синтетичних кейсів встановіть `LLM_PROVIDER=recorded` і `RECORD_MODE=record`; для відтворення без мережі — `RECORD_MODE=replay`. Запис довільного користувацького запиту або фото блокується.
