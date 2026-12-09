"""FastAPI simulated B2B Support Ticket Tracker & instant SQLite snapshot reset server."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.database import PROJECT_ROOT, get_db, get_db_path, get_golden_db_path
from backend.seed import seed_databases

load_dotenv()

_reset_lock = threading.Lock()
_eval_lock = threading.Lock()
_eval_state: dict[str, Any] = {
    "running": False,
    "last_error": None,
    "mode": None,
    "model": None,
}


def _results_path() -> Path:
    raw = os.getenv("RESULTS_PATH")
    if raw:
        candidate = Path(raw)
        return candidate if candidate.is_absolute() else PROJECT_ROOT / candidate
    return PROJECT_ROOT / "results" / "latest_run.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize_ticket(row: Any) -> dict[str, Any]:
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


def _serialize_audit_log(row: Any) -> dict[str, Any]:
    try:
        details = json.loads(row["details"])
    except (TypeError, json.JSONDecodeError):
        details = row["details"]
    return {
        "id": row["id"],
        "ticket_id": row["ticket_id"],
        "action": row["action"],
        "details": details,
        "timestamp": row["timestamp"],
    }


class TicketPatchRequest(BaseModel):
    status: str | None = None
    priority: str | None = None
    assignee_id: str | None = None
    duplicate_of: int | None = None
    tags: list[str] | None = None


class EvalRunRequest(BaseModel):
    mode: str = "mock"
    model: str | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    golden_path = get_golden_db_path()
    active_path = get_db_path()
    if not golden_path.exists() or not active_path.exists():
        seed_databases(golden_path=golden_path, active_path=active_path)
    yield


app = FastAPI(
    title="EvalForge Support Environment API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root() -> dict[str, Any]:
    return {
        "service": "EvalForge Support Environment API",
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
        "endpoints": ["/agents", "/tickets", "/stats", "/results", "/runs", "/eval/run", "/env/reset"],
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/agents")
def list_agents() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT
                a.id,
                a.name,
                a.email,
                a.role,
                a.status,
                a.max_capacity,
                COUNT(CASE WHEN t.status = 'open' THEN 1 END) AS open_ticket_count
            FROM agents a
            LEFT JOIN tickets t ON t.assignee_id = a.id
            GROUP BY a.id
            ORDER BY a.id ASC
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "email": r["email"],
            "role": r["role"],
            "status": r["status"],
            "max_capacity": r["max_capacity"],
            "open_ticket_count": r["open_ticket_count"],
            "available_capacity": r["max_capacity"] - r["open_ticket_count"],
        }
        for r in rows
    ]


@app.get("/tickets")
def list_tickets(
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    assignee_id: str | None = Query(default=None),
    customer_tier: str | None = Query(default=None),
    tag: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if priority is not None:
        clauses.append("priority = ?")
        params.append(priority)
    if assignee_id is not None:
        clauses.append("assignee_id = ?")
        params.append(assignee_id)
    if customer_tier is not None:
        clauses.append("customer_tier = ?")
        params.append(customer_tier)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM tickets {where_sql} ORDER BY id ASC",
            params,
        ).fetchall()

    tickets = [_serialize_ticket(r) for r in rows]
    if tag is not None:
        tickets = [t for t in tickets if tag in t["tags"]]
    return tickets


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
        logs = conn.execute(
            "SELECT * FROM audit_logs WHERE ticket_id = ? ORDER BY id ASC",
            (ticket_id,),
        ).fetchall()

    ticket = _serialize_ticket(row)
    ticket["audit_logs"] = [_serialize_audit_log(log) for log in logs]
    return ticket


@app.patch("/tickets/{ticket_id}")
def patch_ticket(ticket_id: int, payload: TicketPatchRequest) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided to update")

    with get_db() as conn:
        existing = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")

        if "assignee_id" in updates and updates["assignee_id"] is not None:
            agent = conn.execute(
                "SELECT id FROM agents WHERE id = ?", (updates["assignee_id"],)
            ).fetchone()
            if agent is None:
                raise HTTPException(
                    status_code=404, detail=f"Agent {updates['assignee_id']} not found"
                )

        if "duplicate_of" in updates and updates["duplicate_of"] is not None:
            parent = conn.execute(
                "SELECT id FROM tickets WHERE id = ?", (updates["duplicate_of"],)
            ).fetchone()
            if parent is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Duplicate target ticket {updates['duplicate_of']} not found",
                )

        set_clauses: list[str] = []
        params: list[Any] = []
        for field, value in updates.items():
            set_clauses.append(f"{field} = ?")
            params.append(json.dumps(value) if field == "tags" else value)

        params.append(ticket_id)
        conn.execute(
            f"UPDATE tickets SET {', '.join(set_clauses)} WHERE id = ?",
            params,
        )
        conn.execute(
            """
            INSERT INTO audit_logs (ticket_id, action, details, timestamp)
            VALUES (?, ?, ?, ?)
            """,
            (ticket_id, "patch_ticket", json.dumps(updates), _utc_now_iso()),
        )
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()

    return _serialize_ticket(updated)


@app.post("/tickets/{ticket_id}/escalate")
def escalate_ticket(ticket_id: int) -> dict[str, Any]:
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")

        tags: list[str] = json.loads(existing["tags"]) if existing["tags"] else []
        if "escalated" not in tags:
            tags.append("escalated")

        conn.execute(
            "UPDATE tickets SET priority = 'P0', tags = ? WHERE id = ?",
            (json.dumps(tags), ticket_id),
        )
        conn.execute(
            """
            INSERT INTO audit_logs (ticket_id, action, details, timestamp)
            VALUES (?, ?, ?, ?)
            """,
            (
                ticket_id,
                "escalate_ticket",
                json.dumps({"priority": "P0", "added_tag": "escalated"}),
                _utc_now_iso(),
            ),
        )
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()

    return _serialize_ticket(updated)


@app.get("/stats")
def get_stats() -> dict[str, Any]:
    with get_db() as conn:
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS count FROM tickets GROUP BY status"
        ).fetchall()
        priority_rows = conn.execute(
            "SELECT priority, COUNT(*) AS count FROM tickets GROUP BY priority"
        ).fetchall()
        overdue_row = conn.execute(
            "SELECT COUNT(*) AS count FROM tickets WHERE status = 'open' AND sla_hours_remaining < 0"
        ).fetchone()
        total_row = conn.execute("SELECT COUNT(*) AS count FROM tickets").fetchone()

    agents = list_agents()
    by_status = {r["status"]: r["count"] for r in status_rows}
    by_priority = {r["priority"]: r["count"] for r in priority_rows}
    return {
        "total_tickets": total_row["count"],
        "open_tickets": by_status.get("open", 0),
        "overdue_open_tickets": overdue_row["count"],
        "by_status": by_status,
        "by_priority": by_priority,
        "agents": agents,
    }


@app.get("/results")
def get_results() -> dict[str, Any]:
    results_file = _results_path()
    if not results_file.exists():
        return {
            "status": "no_runs_yet",
            "run_timestamp": None,
            "mode": None,
            "model_name": None,
            "summary": {
                "total_tasks": 0,
                "passed_tasks": 0,
                "pass_rate_pct": 0.0,
                "avg_task_latency_ms": 0.0,
                "avg_reset_ms": 0.0,
                "total_tool_calls": 0,
            },
            "tasks": [],
        }
    return json.loads(results_file.read_text(encoding="utf-8"))


@app.get("/runs")
def list_runs() -> list[dict[str, Any]]:
    runs_dir = _results_path().parent / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    runs: list[dict[str, Any]] = []
    for path in sorted(runs_dir.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            runs.append(
                {
                    "run_id": data.get("run_id", path.stem),
                    "run_timestamp": data.get("run_timestamp"),
                    "mode": data.get("mode"),
                    "model_name": data.get("model_name"),
                    "summary": data.get("summary", {}),
                }
            )
        except (ValueError, OSError):
            continue
    return runs


@app.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id):
        raise HTTPException(status_code=400, detail="Invalid run_id format")
    runs_dir = (_results_path().parent / "runs").resolve()
    target = (runs_dir / f"{run_id}.json").resolve()
    if target.parent != runs_dir or not target.exists():
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return json.loads(target.read_text(encoding="utf-8"))


@app.get("/eval/status")
def get_eval_status() -> dict[str, Any]:
    return dict(_eval_state)


@app.post("/eval/run")
def start_eval_run(payload: EvalRunRequest, request: Request) -> dict[str, Any]:
    if payload.mode not in ("mock", "live"):
        raise HTTPException(status_code=400, detail="mode must be 'mock' or 'live'")

    with _eval_lock:
        if _eval_state["running"]:
            raise HTTPException(
                status_code=409,
                detail="An evaluation run is already in progress.",
            )
        _eval_state["running"] = True
        _eval_state["last_error"] = None
        _eval_state["mode"] = payload.mode
        _eval_state["model"] = payload.model

    base_url = str(request.base_url).rstrip("/")

    def _worker() -> None:
        from runner.run_eval import run_benchmark

        try:
            run_benchmark(
                mode=payload.mode,
                base_url=base_url,
                model_override=payload.model or None,
                output_path=_results_path(),
            )
        except Exception as exc:
            _eval_state["last_error"] = str(exc)
        finally:
            _eval_state["running"] = False

    threading.Thread(target=_worker, daemon=True).start()
    return {"status": "started", "mode": payload.mode, "model": payload.model}


@app.post("/env/reset")
def reset_environment(request: Request) -> dict[str, Any]:
    if _eval_state["running"] and request.headers.get("X-EvalForge-Internal") != "1":
        raise HTTPException(
            status_code=409,
            detail="Cannot reset environment while an evaluation run is active.",
        )

    golden_path = get_golden_db_path()
    active_path = get_db_path()

    with _reset_lock:
        if not golden_path.exists():
            seed_databases(golden_path=golden_path, active_path=active_path)

        start = time.perf_counter()
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(f"{active_path}{suffix}")
            if sidecar.exists():
                sidecar.unlink()
        shutil.copy2(golden_path, active_path)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

    return {"status": "reset", "reset_ms": round(elapsed_ms, 3)}
