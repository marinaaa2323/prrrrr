import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    llm_api_key: str
    llm_timeout_s: float
    db_path: str
    log_file: str
    app_version: str
    mock_delay_ms: int
    mock_failure_rate: float
    mock_failure_kind: str
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model_version: str = "configured"
    record_mode: str = "replay"
    recordings_dir: str = "tests/recordings/listing"
    template_path: str = "prompts/listing/v2.md"
    budget_daily_usd: float = 1.0
    input_price_per_million: float = 0.30
    output_price_per_million: float = 2.50
    max_context_tokens: int = 3500
    max_output_tokens: int = 500
    ai_enabled: bool = True
    llm_fallback: str = "mock"
    total_timeout_s: float = 35.0
    attempt_timeout_s: float = 8.0
    idle_timeout_s: float = 5.0
    retry_attempts: int = 2
    retry_base_s: float = 0.25
    retry_max_s: float = 2.0
    breaker_threshold: int = 3
    breaker_recovery_s: float = 30.0
    user_rate_limit: int = 10
    user_rate_window_s: float = 60.0
    provider_concurrency: int = 3
    cache_enabled: bool = True
    cache_ttl_s: float = 300.0


def _git_version() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip() or "dev"
    except (OSError, subprocess.SubprocessError):
        return "dev"


def load_settings(env_file: str | None = None) -> Settings:
    load_dotenv(env_file or ".env")

    provider = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    if provider not in {"mock", "openai_compat", "recorded"}:
        raise ValueError("LLM_PROVIDER must be one of: mock, openai_compat, recorded")

    api_key = os.getenv("LLM_API_KEY", "").strip()
    record_mode = os.getenv("RECORD_MODE", "replay").strip().lower()
    if record_mode not in {"replay", "record", "passthrough"}:
        raise ValueError("RECORD_MODE must be replay, record, or passthrough")
    needs_live_key = provider == "openai_compat" or (
        provider == "recorded" and record_mode in {"record", "passthrough"}
    )
    if needs_live_key and not api_key:
        raise ValueError("LLM_API_KEY is required when the selected provider calls a live API")

    timeout = float(os.getenv("LLM_TIMEOUT_S", "30"))
    delay = int(os.getenv("MOCK_DELAY_MS", "100"))
    failure_rate = float(os.getenv("MOCK_FAILURE_RATE", "0"))
    failure_kind = os.getenv("MOCK_FAILURE_KIND", "unavailable").strip()
    budget_daily_usd = float(os.getenv("BUDGET_DAILY_USD", "1.00"))
    input_price = float(os.getenv("LLM_INPUT_PRICE_PER_MILLION", "0.30"))
    output_price = float(os.getenv("LLM_OUTPUT_PRICE_PER_MILLION", "2.50"))
    max_context_tokens = int(os.getenv("MAX_CONTEXT_TOKENS", "3500"))
    max_output_tokens = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "500"))
    ai_enabled = os.getenv("AI_ENABLED", "1").strip() not in {"0", "false", "no"}
    llm_fallback = os.getenv("LLM_FALLBACK", "mock").strip().lower()
    total_timeout_s = float(os.getenv("LLM_TOTAL_TIMEOUT_S", "35"))
    attempt_timeout_s = float(os.getenv("LLM_ATTEMPT_TIMEOUT_S", "8"))
    idle_timeout_s = float(os.getenv("LLM_IDLE_TIMEOUT_S", "5"))
    retry_attempts = int(os.getenv("LLM_RETRY_ATTEMPTS", "2"))
    retry_base_s = float(os.getenv("LLM_RETRY_BASE_S", "0.25"))
    retry_max_s = float(os.getenv("LLM_RETRY_MAX_S", "2"))
    breaker_threshold = int(os.getenv("BREAKER_FAILURE_THRESHOLD", "3"))
    breaker_recovery_s = float(os.getenv("BREAKER_RECOVERY_S", "30"))
    user_rate_limit = int(os.getenv("USER_RATE_LIMIT", "10"))
    user_rate_window_s = float(os.getenv("USER_RATE_WINDOW_S", "60"))
    provider_concurrency = int(os.getenv("PROVIDER_CONCURRENT_LIMIT", "3"))
    cache_enabled = os.getenv("CACHE_ENABLED", "1").strip() not in {"0", "false", "no"}
    cache_ttl_s = float(os.getenv("CACHE_TTL_S", "300"))

    if timeout <= 0:
        raise ValueError("LLM_TIMEOUT_S must be greater than zero")
    if delay < 0:
        raise ValueError("MOCK_DELAY_MS must not be negative")
    if not 0 <= failure_rate <= 1:
        raise ValueError("MOCK_FAILURE_RATE must be between 0 and 1")
    if failure_kind not in {"timeout", "rate_limit", "unavailable", "invalid_json", "mid_stream", "auth", "bad_request"}:
        raise ValueError("Unsupported MOCK_FAILURE_KIND")
    if budget_daily_usd <= 0 or input_price < 0 or output_price < 0:
        raise ValueError("Budget must be positive and token prices must not be negative")
    if max_context_tokens < 512 or max_output_tokens < 1:
        raise ValueError("Token budgets are outside supported limits")
    if llm_fallback not in {"mock", "none"}:
        raise ValueError("LLM_FALLBACK must be one of: mock, none")
    if total_timeout_s <= 0 or attempt_timeout_s <= 0 or idle_timeout_s <= 0:
        raise ValueError("LLM timeouts must be positive")
    if attempt_timeout_s >= total_timeout_s:
        raise ValueError("LLM_ATTEMPT_TIMEOUT_S must leave time below total timeout")
    if retry_attempts < 1 or retry_attempts > 3:
        raise ValueError("LLM_RETRY_ATTEMPTS must be from 1 to 3")
    if retry_base_s < 0 or retry_max_s < retry_base_s:
        raise ValueError("Retry backoff values are invalid")
    if breaker_threshold < 1 or breaker_recovery_s <= 0:
        raise ValueError("Circuit breaker settings are invalid")
    if user_rate_limit < 1 or user_rate_window_s <= 0:
        raise ValueError("User rate limit settings are invalid")
    if provider_concurrency < 1 or cache_ttl_s <= 0:
        raise ValueError("Concurrency or cache settings are invalid")

    version = os.getenv("APP_VERSION", "").strip() or _git_version()
    db_path = os.getenv("DB_PATH", "data/app.db")
    log_file = os.getenv("LOG_FILE", "data/app.log")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    recordings_dir = os.getenv("RECORDINGS_DIR", "tests/recordings/listing")
    Path(recordings_dir).mkdir(parents=True, exist_ok=True)

    model = os.getenv(
        "LLM_MODEL",
        "mock-listing-v1" if provider == "mock" else "gemini-3.5-flash-lite",
    ).strip()
    return Settings(
        llm_provider=provider,
        llm_model=model,
        llm_api_key=api_key,
        llm_timeout_s=timeout,
        db_path=db_path,
        log_file=log_file,
        app_version=version,
        mock_delay_ms=delay,
        mock_failure_rate=failure_rate,
        mock_failure_kind=failure_kind,
        llm_base_url=os.getenv(
            "LLM_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta/openai/",
        ).strip(),
        llm_model_version=os.getenv("LLM_MODEL_VERSION", model).strip(),
        record_mode=record_mode,
        recordings_dir=recordings_dir,
        template_path=os.getenv("TEMPLATE_PATH", "prompts/listing/v2.md"),
        budget_daily_usd=budget_daily_usd,
        input_price_per_million=input_price,
        output_price_per_million=output_price,
        max_context_tokens=max_context_tokens,
        max_output_tokens=max_output_tokens,
        ai_enabled=ai_enabled,
        llm_fallback=llm_fallback,
        total_timeout_s=total_timeout_s,
        attempt_timeout_s=attempt_timeout_s,
        idle_timeout_s=idle_timeout_s,
        retry_attempts=retry_attempts,
        retry_base_s=retry_base_s,
        retry_max_s=retry_max_s,
        breaker_threshold=breaker_threshold,
        breaker_recovery_s=breaker_recovery_s,
        user_rate_limit=user_rate_limit,
        user_rate_window_s=user_rate_window_s,
        provider_concurrency=provider_concurrency,
        cache_enabled=cache_enabled,
        cache_ttl_s=cache_ttl_s,
    )
