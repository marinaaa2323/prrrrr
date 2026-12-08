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
    if provider not in {"mock", "openai_compat"}:
        raise ValueError("LLM_PROVIDER must be one of: mock, openai_compat")

    api_key = os.getenv("LLM_API_KEY", "").strip()
    if provider != "mock" and not api_key:
        raise ValueError("LLM_API_KEY is required when LLM_PROVIDER is not mock")

    timeout = float(os.getenv("LLM_TIMEOUT_S", "10"))
    delay = int(os.getenv("MOCK_DELAY_MS", "100"))
    failure_rate = float(os.getenv("MOCK_FAILURE_RATE", "0"))
    failure_kind = os.getenv("MOCK_FAILURE_KIND", "unavailable").strip()

    if timeout <= 0:
        raise ValueError("LLM_TIMEOUT_S must be greater than zero")
    if delay < 0:
        raise ValueError("MOCK_DELAY_MS must not be negative")
    if not 0 <= failure_rate <= 1:
        raise ValueError("MOCK_FAILURE_RATE must be between 0 and 1")
    if failure_kind not in {"timeout", "rate_limit", "unavailable", "invalid_json", "mid_stream"}:
        raise ValueError("Unsupported MOCK_FAILURE_KIND")

    version = os.getenv("APP_VERSION", "").strip() or _git_version()
    db_path = os.getenv("DB_PATH", "data/app.db")
    log_file = os.getenv("LOG_FILE", "data/app.log")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)

    return Settings(
        llm_provider=provider,
        llm_model=os.getenv("LLM_MODEL", "mock-listing-v1").strip(),
        llm_api_key=api_key,
        llm_timeout_s=timeout,
        db_path=db_path,
        log_file=log_file,
        app_version=version,
        mock_delay_ms=delay,
        mock_failure_rate=failure_rate,
        mock_failure_kind=failure_kind,
    )
