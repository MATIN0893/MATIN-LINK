import sqlite3
from pathlib import Path

from matin_commander.storage.audit import AuditStore


def test_audit_schema_migrates_existing_records(tmp_path: Path) -> None:
    database = tmp_path / "audit.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE operations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                tool TEXT NOT NULL,
                allowed INTEGER NOT NULL,
                success INTEGER NOT NULL,
                message TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO operations(timestamp, tool, allowed, success, message) "
            "VALUES ('2026-01-01T00:00:00+00:00', 'read_file', 1, 1, 'Completed')"
        )

    audit = AuditStore(database)
    audit.record(
        "write_file",
        False,
        False,
        "Operation failed",
        action="write",
        working_directory=str(tmp_path),
        result="failed",
        duration_seconds=0.25,
        confirmation="denied",
    )
    entries = audit.recent(2)

    assert entries[1]["tool"] == "read_file"
    assert entries[1]["action"] == "unknown"
    assert entries[1]["confirmation"] == "not_requested"
    assert entries[0]["action"] == "write"
    assert entries[0]["working_directory"] == str(tmp_path)
    assert entries[0]["duration_seconds"] == 0.25
    assert entries[0]["confirmation"] == "denied"
