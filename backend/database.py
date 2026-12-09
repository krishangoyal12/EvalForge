"""Short-lived sqlite3 connection helper with DELETE journal mode for instant snapshots."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "active.db"
DEFAULT_GOLDEN_DB_PATH = PROJECT_ROOT / "data" / "golden.db"


def _resolve_path(raw: str | Path | None, default: Path) -> Path:
    if raw is None:
        return default
    candidate = Path(raw)
    if not candidate.is_absolute():
        return PROJECT_ROOT / candidate
    return candidate


def get_db_path() -> Path:
    """Return the active SQLite database path from DB_PATH or default."""
    return _resolve_path(os.getenv("DB_PATH"), DEFAULT_DB_PATH)


def get_golden_db_path() -> Path:
    """Return the golden snapshot SQLite database path from GOLDEN_DB_PATH or default."""
    return _resolve_path(os.getenv("GOLDEN_DB_PATH"), DEFAULT_GOLDEN_DB_PATH)


def configure_connection(conn: sqlite3.Connection, enforce_delete_journal: bool = False) -> None:
    """Apply SQLite pragmas guaranteeing foreign keys and zero WAL sidecar files."""
    if enforce_delete_journal:
        conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA foreign_keys=ON;")


@contextmanager
def get_db(
    db_path: str | Path | None = None,
    *,
    enforce_delete_journal: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Open a short-lived, context-managed sqlite3 connection and always close it."""
    target = _resolve_path(db_path, get_db_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        configure_connection(conn, enforce_delete_journal=enforce_delete_journal)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
