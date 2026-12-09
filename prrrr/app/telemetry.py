import json
from datetime import datetime, timezone
from pathlib import Path
from logging.handlers import RotatingFileHandler
import logging


ALLOWED_FIELDS = {
    "request_id", "layer", "operation", "status", "provider", "model",
    "model_version", "template_version", "schema_version", "attempt",
    "duration_ms", "elapsed_ms", "error_kind", "retryable", "cached",
    "cache_hit", "fallback", "fallback_provider", "tokens_input",
    "tokens_output", "cost_usd", "breaker_state", "stage", "kind",
    "validation_issues", "context", "template_version", "attempt",
}


class RequestTelemetry:
    def __init__(self, log_file: str):
        self.log_file = log_file
        self.logger = logging.getLogger(f"listing.{abs(hash(log_file))}")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        if not self.logger.handlers:
            Path(log_file).parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            self.logger.addHandler(handler)

    def emit(self, request_id: str, layer: str, operation: str, status: str, **details):
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "layer": layer,
            "operation": operation,
            "status": status,
            **{
                key: value
                for key, value in details.items()
                if key in ALLOWED_FIELDS
            },
        }
        self.logger.info(json.dumps(record, ensure_ascii=False))
