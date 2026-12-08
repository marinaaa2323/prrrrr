import sqlite3
from datetime import date
from pathlib import Path

from app.models import ProviderError


class DailyBudget:
    def __init__(self, db_path: str, limit_usd: float):
        self.db_path = db_path
        self.limit_usd = limit_usd
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS budget_usage (
                    request_id TEXT PRIMARY KEY,
                    usage_day TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )

    def reserve(self, request_id: str, amount_usd: float) -> None:
        today = date.today().isoformat()
        with sqlite3.connect(self.db_path, isolation_level=None) as connection:
            connection.execute("BEGIN IMMEDIATE")
            spent = connection.execute(
                "SELECT COALESCE(SUM(amount_usd), 0) FROM budget_usage WHERE usage_day = ?",
                (today,),
            ).fetchone()[0]
            if spent + amount_usd > self.limit_usd:
                connection.execute("ROLLBACK")
                raise ProviderError(
                    "budget",
                    "Досягнуто денного ліміту витрат на AI",
                    False,
                )
            connection.execute(
                "INSERT INTO budget_usage(request_id, usage_day, amount_usd, status) "
                "VALUES (?, ?, ?, 'reserved')",
                (request_id, today, amount_usd),
            )
            connection.execute("COMMIT")

    def settle(self, request_id: str, actual_cost_usd: float) -> None:
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "UPDATE budget_usage SET amount_usd = ?, status = 'settled' WHERE request_id = ?",
                (max(0.0, actual_cost_usd), request_id),
            )
