import json
from datetime import datetime, timezone
from pathlib import Path


class RequestTelemetry:
    def __init__(self, log_file: str):
        self.log_file = log_file

    def emit(self, request_id: str, layer: str, operation: str, status: str, **details):
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "layer": layer,
            "operation": operation,
            "status": status,
            **details,
        }
        Path(self.log_file).parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_file, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
