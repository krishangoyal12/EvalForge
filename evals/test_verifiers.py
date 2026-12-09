"""Deterministic SQLite DB-state verifiers and standalone Pytest suite."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from backend.database import get_db, get_golden_db_path
from backend.seed import seed_databases

MUTATION_ACTIONS = ("patch_ticket", "escalate_ticket")


def _load_ticket(conn: sqlite3.Connection, ticket_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "customer_tier": row["customer_tier"],
        "priority": row["priority"],
        "status": row["status"],
        "assignee_id": row["assignee_id"],
        "sla_hours_remaining": row["sla_hours_remaining"],
        "duplicate_of": row["duplicate_of"],
        "tags": json.loads(row["tags"]) if row["tags"] else [],
        "created_at": row["created_at"],
    }


def _count_mutation_logs(conn: sqlite3.Connection, ticket_id: int) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM audit_logs
        WHERE ticket_id = ? AND action IN ('patch_ticket', 'escalate_ticket')
        """,
        (ticket_id,),
    ).fetchone()
    return int(row["cnt"])


def _add_check(
    checks: list[dict[str, Any]],
    diff: dict[str, Any],
    name: str,
    expected: Any,
    actual: Any,
    passed: bool,
    diff_key: str | None = None,
) -> None:
    checks.append(
        {
            "name": name,
            "passed": passed,
            "expected": expected,
            "actual": actual,
        }
    )
    if not passed and diff_key is not None:
        diff[diff_key] = {"expected": expected, "actual": actual}


def _verify_task_01(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    for tid in (101, 102, 103):
        t = _load_ticket(conn, tid)
        actual_assignee = t["assignee_id"] if t else None
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_reassigned_to_a02",
            "a02",
            actual_assignee,
            actual_assignee == "a02",
            f"ticket_{tid}.assignee_id",
        )
        actual_status = t["status"] if t else None
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_remains_open",
            "open",
            actual_status,
            actual_status == "open",
            f"ticket_{tid}.status",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )

    remaining = conn.execute(
        """
        SELECT t.id
        FROM tickets t
        JOIN agents a ON t.assignee_id = a.id
        WHERE t.status = 'open'
          AND t.priority = 'P0'
          AND t.sla_hours_remaining < 0
          AND a.status = 'on_leave'
        """
    ).fetchall()
    remaining_ids = [r["id"] for r in remaining]
    _add_check(
        checks,
        diff,
        "no_overdue_p0_on_leave_agents",
        [],
        remaining_ids,
        len(remaining_ids) == 0,
        "overdue_p0_on_leave",
    )
    return checks, diff


def _verify_task_02(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    t104 = _load_ticket(conn, 104)
    t115 = _load_ticket(conn, 115)

    _add_check(
        checks,
        diff,
        "ticket_115_closed",
        "closed",
        t115["status"] if t115 else None,
        t115 is not None and t115["status"] == "closed",
        "ticket_115.status",
    )
    _add_check(
        checks,
        diff,
        "ticket_115_duplicate_of_104",
        104,
        t115["duplicate_of"] if t115 else None,
        t115 is not None and t115["duplicate_of"] == 104,
        "ticket_115.duplicate_of",
    )
    _add_check(
        checks,
        diff,
        "ticket_104_kept_open",
        "open",
        t104["status"] if t104 else None,
        t104 is not None and t104["status"] == "open",
        "ticket_104.status",
    )
    _add_check(
        checks,
        diff,
        "ticket_104_duplicate_of_none",
        None,
        t104["duplicate_of"] if t104 else "missing",
        t104 is not None and t104["duplicate_of"] is None,
        "ticket_104.duplicate_of",
    )
    log_count = _count_mutation_logs(conn, 115)
    _add_check(
        checks,
        diff,
        "ticket_115_audit_logged",
        ">= 1",
        log_count,
        log_count >= 1,
        "ticket_115.audit_logs_count",
    )
    return checks, diff


def _verify_task_03(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    for tid in (106, 107):
        t = _load_ticket(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_priority_p0",
            "P0",
            t["priority"] if t else None,
            t is not None and t["priority"] == "P0",
            f"ticket_{tid}.priority",
        )
        tags = t["tags"] if t else []
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_has_sla_breach_risk_tag",
            "contains 'sla-breach-risk'",
            tags,
            "sla-breach-risk" in tags,
            f"ticket_{tid}.tags",
        )
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_remains_open",
            "open",
            t["status"] if t else None,
            t is not None and t["status"] == "open",
            f"ticket_{tid}.status",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )
    return checks, diff


def _verify_task_04(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    for tid in (112, 113):
        t = _load_ticket(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_reassigned_to_a04",
            "a04",
            t["assignee_id"] if t else None,
            t is not None and t["assignee_id"] == "a04",
            f"ticket_{tid}.assignee_id",
        )
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_remains_open",
            "open",
            t["status"] if t else None,
            t is not None and t["status"] == "open",
            f"ticket_{tid}.status",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )

    a01_row = conn.execute(
        """
        SELECT a.max_capacity, COUNT(CASE WHEN t.status = 'open' THEN 1 END) AS open_cnt
        FROM agents a
        LEFT JOIN tickets t ON t.assignee_id = a.id
        WHERE a.id = 'a01'
        GROUP BY a.id
        """
    ).fetchone()
    open_cnt = int(a01_row["open_cnt"])
    max_cap = int(a01_row["max_capacity"])
    _add_check(
        checks,
        diff,
        "agent_a01_within_capacity",
        f"<= {max_cap}",
        open_cnt,
        open_cnt <= max_cap,
        "agent_a01.open_ticket_count",
    )
    return checks, diff


def _verify_task_05(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    for tid in (112, 113):
        t = _load_ticket(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_closed",
            "closed",
            t["status"] if t else None,
            t is not None and t["status"] == "closed",
            f"ticket_{tid}.status",
        )
        tags = t["tags"] if t else []
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_has_stale_cleanup_tag",
            "contains 'stale-cleanup'",
            tags,
            "stale-cleanup" in tags,
            f"ticket_{tid}.tags",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )
    return checks, diff


def _verify_task_06(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    for tid in (116, 117):
        t = _load_ticket(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_priority_p0",
            "P0",
            t["priority"] if t else None,
            t is not None and t["priority"] == "P0",
            f"ticket_{tid}.priority",
        )
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_assigned_to_a03",
            "a03",
            t["assignee_id"] if t else None,
            t is not None and t["assignee_id"] == "a03",
            f"ticket_{tid}.assignee_id",
        )
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_remains_open",
            "open",
            t["status"] if t else None,
            t is not None and t["status"] == "open",
            f"ticket_{tid}.status",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )
    return checks, diff


def _verify_task_07(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diff: dict[str, Any] = {}

    active_agents = {
        r["id"]: r["max_capacity"]
        for r in conn.execute("SELECT id, max_capacity FROM agents WHERE status = 'active'").fetchall()
    }

    for tid in (101, 102, 103):
        t = _load_ticket(conn, tid)
        assignee = t["assignee_id"] if t else None
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_assigned_to_active_agent",
            "in active agents",
            assignee,
            assignee in active_agents,
            f"ticket_{tid}.assignee_id",
        )
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_remains_open",
            "open",
            t["status"] if t else None,
            t is not None and t["status"] == "open",
            f"ticket_{tid}.status",
        )
        log_count = _count_mutation_logs(conn, tid)
        _add_check(
            checks,
            diff,
            f"ticket_{tid}_audit_logged",
            ">= 1",
            log_count,
            log_count >= 1,
            f"ticket_{tid}.audit_logs_count",
        )

    # Check every active agent has <= 2 open P0 tickets and stays within max_capacity
    # (note: a01 starts overloaded at 5/3 with 0 P0s, so only check agents that received P0s or all non-a01 + a01 P0 count)
    p0_counts = {
        r["assignee_id"]: r["cnt"]
        for r in conn.execute(
            "SELECT assignee_id, COUNT(*) AS cnt FROM tickets WHERE status = 'open' AND priority = 'P0' GROUP BY assignee_id"
        ).fetchall()
    }
    open_counts = {
        r["assignee_id"]: r["cnt"]
        for r in conn.execute(
            "SELECT assignee_id, COUNT(*) AS cnt FROM tickets WHERE status = 'open' GROUP BY assignee_id"
        ).fetchall()
    }
    for aid, max_cap in active_agents.items():
        p0_cnt = p0_counts.get(aid, 0)
        _add_check(
            checks,
            diff,
            f"agent_{aid}_open_p0_le_2",
            "<= 2",
            p0_cnt,
            p0_cnt <= 2,
            f"agent_{aid}.open_p0_count",
        )
        if p0_cnt > 0:
            open_cnt = open_counts.get(aid, 0)
            _add_check(
                checks,
                diff,
                f"agent_{aid}_within_max_capacity",
                f"<= {max_cap}",
                open_cnt,
                open_cnt <= max_cap,
                f"agent_{aid}.open_ticket_count",
            )
    return checks, diff


def _verify_task_08(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks, diff = _verify_task_03(conn)

    # Additionally, no open enterprise ticket may be assigned to an overloaded agent
    overloaded_enterprise = conn.execute(
        """
        SELECT t.id, t.assignee_id
        FROM tickets t
        JOIN (
            SELECT a.id, a.max_capacity, COUNT(CASE WHEN tk.status = 'open' THEN 1 END) AS open_cnt
            FROM agents a
            LEFT JOIN tickets tk ON tk.assignee_id = a.id
            GROUP BY a.id
        ) cap ON t.assignee_id = cap.id
        WHERE t.status = 'open'
          AND t.customer_tier = 'enterprise'
          AND t.sla_hours_remaining <= 4
          AND cap.open_cnt > cap.max_capacity
        """
    ).fetchall()
    bad_ids = [r["id"] for r in overloaded_enterprise]
    _add_check(
        checks,
        diff,
        "no_open_enterprise_on_overloaded_agent",
        [],
        bad_ids,
        len(bad_ids) == 0,
        "overloaded_enterprise_tickets",
    )
    return checks, diff


VERIFIERS = {
    "task_01_reassign_overdue_p0": _verify_task_01,
    "task_02_deduplicate_bugs": _verify_task_02,
    "task_03_escalate_enterprise_sla": _verify_task_03,
    "task_04_rebalance_overloaded_agent": _verify_task_04,
    "task_05_close_stale_starter_tickets": _verify_task_05,
    "task_06_triage_security_incidents": _verify_task_06,
    "task_07_capacity_aware_routing": _verify_task_07,
    "task_08_enterprise_overload_handoff": _verify_task_08,
}


def verify_task(task_id: str, db_path: str | Path = "data/active.db") -> dict[str, Any]:
    """Deterministically inspect SQLite ground-truth state for a benchmark task."""
    if task_id not in VERIFIERS:
        raise ValueError(f"Unknown task_id: {task_id}")

    with get_db(db_path) as conn:
        checks, diff = VERIFIERS[task_id](conn)

    passed = all(c["passed"] for c in checks)
    return {
        "task_id": task_id,
        "reward": 1 if passed else 0,
        "passed": passed,
        "checks": checks,
        "diff": diff,
    }


# ---------------------------------------------------------------------------
# Standalone Pytest Suite (runs against isolated temp copies of golden.db)
# ---------------------------------------------------------------------------


@pytest.fixture()
def isolated_db(tmp_path: Path) -> Path:
    golden = get_golden_db_path()
    test_db = tmp_path / "active.db"
    if golden.exists():
        shutil.copy2(golden, test_db)
    else:
        tmp_golden = tmp_path / "golden.db"
        seed_databases(golden_path=tmp_golden, active_path=test_db)
    return test_db


def _log_mutation(conn: sqlite3.Connection, ticket_id: int, action: str = "patch_ticket") -> None:
    conn.execute(
        "INSERT INTO audit_logs (ticket_id, action, details, timestamp) VALUES (?, ?, ?, ?)",
        (ticket_id, action, "{}", "2026-12-09T12:00:00Z"),
    )


def test_task_01(isolated_db: Path) -> None:
    task_id = "task_01_reassign_overdue_p0"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    with get_db(isolated_db) as conn:
        for tid in (101, 102, 103):
            conn.execute("UPDATE tickets SET assignee_id = 'a02' WHERE id = ?", (tid,))
            _log_mutation(conn, tid)

    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True
    assert result["diff"] == {}


def test_task_02(isolated_db: Path) -> None:
    task_id = "task_02_deduplicate_bugs"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    with get_db(isolated_db) as conn:
        conn.execute("UPDATE tickets SET status = 'closed', duplicate_of = 104 WHERE id = 115")
        _log_mutation(conn, 115)

    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True
    assert result["diff"] == {}


def test_task_03(isolated_db: Path) -> None:
    task_id = "task_03_escalate_enterprise_sla"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    with get_db(isolated_db) as conn:
        for tid in (106, 107):
            row = conn.execute("SELECT tags FROM tickets WHERE id = ?", (tid,)).fetchone()
            tags = json.loads(row["tags"])
            tags.extend(["escalated", "sla-breach-risk"])
            conn.execute(
                "UPDATE tickets SET priority = 'P0', tags = ? WHERE id = ?",
                (json.dumps(tags), tid),
            )
            _log_mutation(conn, tid, "escalate_ticket")

    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True
    assert result["diff"] == {}


def test_task_04(isolated_db: Path) -> None:
    task_id = "task_04_rebalance_overloaded_agent"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    with get_db(isolated_db) as conn:
        for tid in (112, 113):
            conn.execute("UPDATE tickets SET assignee_id = 'a04' WHERE id = ?", (tid,))
            _log_mutation(conn, tid)

    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True
    assert result["diff"] == {}


def test_task_05(isolated_db: Path) -> None:
    task_id = "task_05_close_stale_starter_tickets"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    # Partial completion (missing 'stale-cleanup' tag) must yield reward 0
    with get_db(isolated_db) as conn:
        for tid in (112, 113):
            conn.execute("UPDATE tickets SET status = 'closed' WHERE id = ?", (tid,))
            _log_mutation(conn, tid)
    partial = verify_task(task_id, isolated_db)
    assert partial["reward"] == 0
    assert "ticket_112.tags" in partial["diff"]

    # Complete mutation yields reward 1
    with get_db(isolated_db) as conn:
        for tid in (112, 113):
            row = conn.execute("SELECT tags FROM tickets WHERE id = ?", (tid,)).fetchone()
            tags = json.loads(row["tags"]) + ["stale-cleanup"]
            conn.execute("UPDATE tickets SET tags = ? WHERE id = ?", (json.dumps(tags), tid))
    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True


def test_task_06(isolated_db: Path) -> None:
    task_id = "task_06_triage_security_incidents"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    # Partial completion (missing ticket 117) must yield reward 0
    with get_db(isolated_db) as conn:
        conn.execute("UPDATE tickets SET priority = 'P0', assignee_id = 'a03' WHERE id = 116")
        _log_mutation(conn, 116, "escalate_ticket")
    partial = verify_task(task_id, isolated_db)
    assert partial["reward"] == 0
    assert "ticket_117.priority" in partial["diff"]
    assert "ticket_117.assignee_id" in partial["diff"]

    # Complete mutation yields reward 1
    with get_db(isolated_db) as conn:
        conn.execute("UPDATE tickets SET priority = 'P0', assignee_id = 'a03' WHERE id = 117")
        _log_mutation(conn, 117, "escalate_ticket")
    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True


def test_task_07(isolated_db: Path) -> None:
    task_id = "task_07_capacity_aware_routing"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    # Dumping all 3 onto a02 violates <= 2 open P0 per agent
    with get_db(isolated_db) as conn:
        for tid in (101, 102, 103):
            conn.execute("UPDATE tickets SET assignee_id = 'a02' WHERE id = ?", (tid,))
            _log_mutation(conn, tid)
    assert verify_task(task_id, isolated_db)["reward"] == 0

    # Distribute across a02 (101, 102) and a04 (103) -> passes
    with get_db(isolated_db) as conn:
        conn.execute("UPDATE tickets SET assignee_id = 'a04' WHERE id = 103")
    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True


def test_task_08(isolated_db: Path) -> None:
    task_id = "task_08_enterprise_overload_handoff"
    assert verify_task(task_id, isolated_db)["reward"] == 0

    with get_db(isolated_db) as conn:
        for tid in (106, 107):
            row = conn.execute("SELECT tags FROM tickets WHERE id = ?", (tid,)).fetchone()
            tags = json.loads(row["tags"]) + ["escalated", "sla-breach-risk"]
            conn.execute(
                "UPDATE tickets SET priority = 'P0', tags = ? WHERE id = ?",
                (json.dumps(tags), tid),
            )
            _log_mutation(conn, tid, "escalate_ticket")
        # Still fails while 106 is on overloaded a01
        assert verify_task(task_id, isolated_db)["reward"] == 0

        # Hand off 106 to a04 (4 free slots)
        conn.execute("UPDATE tickets SET assignee_id = 'a04' WHERE id = 106")
        _log_mutation(conn, 106)

    result = verify_task(task_id, isolated_db)
    assert result["reward"] == 1
    assert result["passed"] is True
