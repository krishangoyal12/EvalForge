"""Deterministic seed generator for data/golden.db and data/active.db."""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.database import (
    atomic_copy_db,
    configure_connection,
    ensure_env_meta,
    get_db,
    get_db_path,
    get_golden_db_path,
    remove_sidecars,
)

AGENTS_SEED: list[tuple[str, str, str, str, str, int]] = [
    ("a01", "Aarav Sharma", "aarav.sharma@evalforge.io", "Senior Support", "active", 3),
    ("a02", "Priya Nair", "priya.nair@evalforge.io", "Support Engineer", "active", 4),
    ("a03", "Kabir Mehta", "kabir.mehta@evalforge.io", "Security Lead", "active", 4),
    ("a04", "Rohan Verma", "rohan.verma@evalforge.io", "Support Engineer", "active", 6),
    ("a05", "Meera Iyer", "meera.iyer@evalforge.io", "Support Engineer", "on_leave", 4),
    ("a06", "Dev Kapoor", "dev.kapoor@evalforge.io", "Billing Specialist", "on_leave", 3),
]

TICKETS_SEED: list[tuple[int, str, str, str, str, str, int, int | None, list[str], str]] = [
    (
        101,
        "Production auth service returning 502 on SSO callback",
        "growth",
        "P0",
        "open",
        "a05",
        -8,
        None,
        ["auth", "sso", "incident"],
        "2026-12-08T08:15:00Z",
    ),
    (
        102,
        "EU database read replica lag exceeding 90 seconds",
        "pro",
        "P0",
        "open",
        "a05",
        -5,
        None,
        ["database", "latency"],
        "2026-12-08T09:30:00Z",
    ),
    (
        103,
        "Automated invoice PDF generation failing for annual renewals",
        "growth",
        "P0",
        "open",
        "a06",
        -3,
        None,
        ["billing", "invoices"],
        "2026-12-08T11:00:00Z",
    ),
    (
        104,
        "Webhook delivery timeout on EU-West cluster",
        "growth",
        "P1",
        "open",
        "a02",
        16,
        None,
        ["webhooks", "bug"],
        "2026-12-08T12:10:00Z",
    ),
    (
        105,
        "Export CSV truncates UTF-8 characters in customer names",
        "starter",
        "P2",
        "closed",
        "a02",
        12,
        None,
        ["exports", "resolved"],
        "2026-12-06T14:20:00Z",
    ),
    (
        106,
        "Multi-region failover test stuck in pending state",
        "enterprise",
        "P1",
        "open",
        "a01",
        2,
        None,
        ["failover", "infrastructure"],
        "2026-12-09T04:00:00Z",
    ),
    (
        107,
        "Dedicated VPC peering route drops packets under peak load",
        "enterprise",
        "P2",
        "open",
        "a03",
        4,
        None,
        ["networking", "vpc"],
        "2026-12-09T05:30:00Z",
    ),
    (
        108,
        "Rate-limit headers missing on v2 batch endpoint",
        "growth",
        "P2",
        "open",
        "a01",
        18,
        None,
        ["api", "rate-limit"],
        "2026-12-09T06:15:00Z",
    ),
    (
        109,
        "Custom dashboard widget fails to save timezone preference",
        "pro",
        "P2",
        "open",
        "a04",
        22,
        None,
        ["dashboard", "ui"],
        "2026-12-09T07:00:00Z",
    ),
    (
        110,
        "Scheduled weekly digest email delivered twice",
        "growth",
        "P3",
        "closed",
        "a04",
        24,
        None,
        ["notifications"],
        "2026-12-05T10:45:00Z",
    ),
    (
        111,
        "SCIM group sync skips archived roles",
        "enterprise",
        "P2",
        "closed",
        "a03",
        10,
        None,
        ["scim", "identity"],
        "2026-12-05T16:00:00Z",
    ),
    (
        112,
        "Legacy Zapier integration tooltip shows broken docs link",
        "starter",
        "P3",
        "open",
        "a01",
        -72,
        None,
        ["docs", "integrations"],
        "2026-12-03T09:00:00Z",
    ),
    (
        113,
        "Dark mode contrast too low on billing history table",
        "starter",
        "P3",
        "open",
        "a01",
        -60,
        None,
        ["ui", "accessibility"],
        "2026-12-04T11:30:00Z",
    ),
    (
        114,
        "Stripe webhook signature rotation guide request",
        "starter",
        "P3",
        "closed",
        "a06",
        8,
        None,
        ["billing", "docs"],
        "2026-12-04T15:00:00Z",
    ),
    (
        115,
        "Webhook delivery timeout on EU-West cluster",
        "growth",
        "P1",
        "open",
        "a03",
        20,
        None,
        ["webhooks", "bug"],
        "2026-12-09T08:45:00Z",
    ),
    (
        116,
        "Unauthenticated workspace invite token replay vulnerability",
        "enterprise",
        "P1",
        "open",
        "a01",
        10,
        None,
        ["security", "auth"],
        "2026-12-09T09:15:00Z",
    ),
    (
        117,
        "API key revocation propagation delayed by 15 minutes",
        "growth",
        "P2",
        "open",
        "a04",
        14,
        None,
        ["security", "api-keys"],
        "2026-12-09T10:00:00Z",
    ),
    (
        118,
        "Audit log export fails for date ranges over 90 days",
        "enterprise",
        "P2",
        "closed",
        "a01",
        15,
        None,
        ["audit", "exports"],
        "2026-12-02T13:20:00Z",
    ),
    (
        119,
        "Slack alert bot drops emoji reactions in thread replies",
        "pro",
        "P3",
        "closed",
        "a05",
        30,
        None,
        ["slack", "notifications"],
        "2026-12-01T17:10:00Z",
    ),
    (
        120,
        "Role-based access matrix CSV missing read-only label",
        "pro",
        "P3",
        "closed",
        "a02",
        19,
        None,
        ["rbac", "exports"],
        "2026-12-01T18:00:00Z",
    ),
]


def _remove_with_sidecars(db_path: Path) -> None:
    if db_path.exists():
        db_path.unlink()
    remove_sidecars(db_path)


def seed_golden_db(golden_path: Path | None = None) -> Path:
    """Create deterministic golden.db without touching active.db."""
    golden = golden_path or get_golden_db_path()
    golden.parent.mkdir(parents=True, exist_ok=True)
    _remove_with_sidecars(golden)

    conn = sqlite3.connect(str(golden), timeout=10.0)
    try:
        configure_connection(conn, enforce_delete_journal=True)
        conn.executescript(
            """
            CREATE TABLE agents (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                max_capacity INTEGER NOT NULL
            );

            CREATE TABLE tickets (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                customer_tier TEXT NOT NULL,
                priority TEXT NOT NULL,
                status TEXT NOT NULL,
                assignee_id TEXT,
                sla_hours_remaining INTEGER NOT NULL,
                duplicate_of INTEGER,
                tags TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (assignee_id) REFERENCES agents(id),
                FOREIGN KEY (duplicate_of) REFERENCES tickets(id)
            );

            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                FOREIGN KEY (ticket_id) REFERENCES tickets(id)
            );

            CREATE TABLE env_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )

        conn.executemany(
            """
            INSERT INTO agents (id, name, email, role, status, max_capacity)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            AGENTS_SEED,
        )

        ticket_rows = [
            (
                tid,
                title,
                tier,
                priority,
                status,
                assignee_id,
                sla,
                dup_of,
                json.dumps(tags),
                created_at,
            )
            for (
                tid,
                title,
                tier,
                priority,
                status,
                assignee_id,
                sla,
                dup_of,
                tags,
                created_at,
            ) in TICKETS_SEED
        ]
        conn.executemany(
            """
            INSERT INTO tickets (
                id, title, customer_tier, priority, status,
                assignee_id, sla_hours_remaining, duplicate_of, tags, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ticket_rows,
        )
        conn.execute(
            "INSERT INTO env_meta (key, value) VALUES ('episode_id', ?)",
            (str(uuid.uuid4()),),
        )
        conn.commit()
    finally:
        conn.close()

    return golden


def ensure_databases(
    golden_path: Path | None = None,
    active_path: Path | None = None,
) -> tuple[Path, Path]:
    """Safe startup initializer: never overwrites an existing active.db."""
    golden = golden_path or get_golden_db_path()
    active = active_path or get_db_path()

    if not golden.exists():
        seed_golden_db(golden_path=golden)

    if not active.exists():
        atomic_copy_db(golden, active)
    else:
        # Ensure env_meta/episode_id exists on pre-existing active.db without altering tickets/logs
        with get_db(active) as conn:
            ensure_env_meta(conn)
            row = conn.execute("SELECT value FROM env_meta WHERE key = 'episode_id'").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO env_meta (key, value) VALUES ('episode_id', ?)",
                    (str(uuid.uuid4()),),
                )

    return golden, active


def seed_databases(
    golden_path: Path | None = None,
    active_path: Path | None = None,
) -> tuple[Path, Path]:
    """Create deterministic golden.db and overwrite active.db (explicit CLI re-seed)."""
    golden = seed_golden_db(golden_path=golden_path)
    active = active_path or get_db_path()
    _remove_with_sidecars(active)
    atomic_copy_db(golden, active)
    return golden, active


if __name__ == "__main__":
    golden_db, active_db = seed_databases()
    print(f"Seeded golden DB at {golden_db} and copied to active DB at {active_db}")
