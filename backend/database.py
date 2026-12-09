"""Short-lived sqlite3 connection helper with DELETE journal mode for instant snapshots."""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
import uuid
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


def remove_sidecars(db_path: Path) -> None:
    """Delete any SQLite journal/WAL/SHM sidecar files for db_path."""
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            sidecar.unlink()


def ensure_env_meta(conn: sqlite3.Connection) -> None:
    """Create env_meta table if absent (for backward compatibility with older DBs)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS env_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )


def get_episode_id(db_path: str | Path | None = None) -> str | None:
    """Read the current episode_id from env_meta, returning None if DB/key is absent."""
    target = _resolve_path(db_path, get_db_path())
    if not target.exists():
        return None
    with get_db(target) as conn:
        ensure_env_meta(conn)
        row = conn.execute("SELECT value FROM env_meta WHERE key = 'episode_id'").fetchone()
        return str(row["value"]) if row else None


def set_episode_id(episode_id: str, db_path: str | Path | None = None) -> str:
    """Persist episode_id in env_meta and return it."""
    with get_db(db_path) as conn:
        ensure_env_meta(conn)
        conn.execute(
            """
            INSERT INTO env_meta (key, value) VALUES ('episode_id', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (episode_id,),
        )
    return episode_id


def atomic_copy_db(
    src: Path,
    dst: Path,
    *,
    episode_id: str | None = None,
) -> str:
    """Atomically copy src SQLite DB to dst via staging temp file + os.replace."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.with_name(f".{dst.name}.tmp.{uuid.uuid4().hex}")
    new_episode_id = episode_id or str(uuid.uuid4())
    try:
        shutil.copy2(src, tmp_path)
        with get_db(tmp_path, enforce_delete_journal=True) as conn:
            ensure_env_meta(conn)
            conn.execute(
                """
                INSERT INTO env_meta (key, value) VALUES ('episode_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (new_episode_id,),
            )
        remove_sidecars(tmp_path)
        remove_sidecars(dst)

        for attempt in range(5):
            try:
                os.replace(tmp_path, dst)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        remove_sidecars(tmp_path)

    return new_episode_id
