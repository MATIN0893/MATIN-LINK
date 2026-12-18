from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


class AuditStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS operations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    success INTEGER NOT NULL,
                    message TEXT NOT NULL,
                    action TEXT NOT NULL DEFAULT 'unknown',
                    working_directory TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL DEFAULT 'unknown',
                    exit_code INTEGER,
                    duration_seconds REAL NOT NULL DEFAULT 0,
                    confirmation TEXT NOT NULL DEFAULT 'not_requested'
                )
                """
            )
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(operations)"
                )
            }
            migrations = {
                "action": "TEXT NOT NULL DEFAULT 'unknown'",
                "working_directory": "TEXT NOT NULL DEFAULT ''",
                "result": "TEXT NOT NULL DEFAULT 'unknown'",
                "exit_code": "INTEGER",
                "duration_seconds": "REAL NOT NULL DEFAULT 0",
                "confirmation": "TEXT NOT NULL DEFAULT 'not_requested'",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE operations ADD COLUMN {name} {definition}"
                    )

    def record(
        self,
        tool: str,
        allowed: bool,
        success: bool,
        message: str,
        *,
        action: str = "unknown",
        working_directory: str = "",
        result: str | None = None,
        exit_code: int | None = None,
        duration_seconds: float = 0,
        confirmation: str = "not_requested",
    ) -> None:
        status = result or ("succeeded" if success else "failed")
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO operations(
                    timestamp, tool, allowed, success, message, action,
                    working_directory, result, exit_code, duration_seconds,
                    confirmation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (datetime.now(timezone.utc).isoformat(), tool, int(allowed),
                 int(success), message[:2000], action[:64],
                 working_directory[:1000], status[:64], exit_code,
                 max(0.0, float(duration_seconds)), confirmation[:32]),
            )

    def recent(self, limit: int = 100) -> list[dict]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM operations ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [dict(row) for row in rows]
