import sqlite3
from pathlib import Path
from typing import Protocol

from app.models import StoredRequest


class Storage(Protocol):
    def save(self, record: StoredRequest) -> None: ...
    def get(self, request_id: str) -> StoredRequest | None: ...


class SQLiteStorage:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    input_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_kind TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )

    def save(self, record: StoredRequest) -> None:
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO requests
                (request_id, input_json, status, result_json, error_kind, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.request_id,
                    record.input.model_dump_json(),
                    record.status,
                    record.result.model_dump_json() if record.result else None,
                    record.error_kind,
                    record.created_at,
                ),
            )

    def get(self, request_id: str) -> StoredRequest | None:
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT request_id, input_json, status, result_json, error_kind, created_at "
                "FROM requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        if not row:
            return None

        import json
        from app.models import ListingInput, ListingResult

        return StoredRequest(
            request_id=row[0],
            input=ListingInput.model_validate_json(row[1]),
            status=row[2],
            result=ListingResult.model_validate(json.loads(row[3])) if row[3] else None,
            error_kind=row[4],
            created_at=row[5],
        )


class InMemoryStorage:
    def __init__(self):
        self.records: dict[str, StoredRequest] = {}

    def save(self, record: StoredRequest) -> None:
        self.records[record.request_id] = record

    def get(self, request_id: str) -> StoredRequest | None:
        return self.records.get(request_id)
