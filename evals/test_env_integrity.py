"""Integrity tests for safe startup seeding, atomic resets, eval locks, and episode_id checks."""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.main import app
from backend.seed import seed_databases
from runner.run_eval import EnvironmentToolbox, _dispatch_tool, _groq_tool_definitions, run_benchmark


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    golden = tmp_path / "golden.db"
    active = tmp_path / "active.db"
    monkeypatch.setenv("GOLDEN_DB_PATH", str(golden))
    monkeypatch.setenv("DB_PATH", str(active))
    monkeypatch.setenv("RESULTS_PATH", str(tmp_path / "results" / "latest_run.json"))
    seed_databases(golden_path=golden, active_path=active)
    return golden, active


def test_startup_does_not_clobber_existing_active_db(isolated_env: tuple[Path, Path]) -> None:
    golden, active = isolated_env

    # Mutate active.db directly and remove golden.db to simulate container restart
    with get_db(active) as conn:
        conn.execute("UPDATE tickets SET assignee_id = 'a02' WHERE id = 101")
    golden.unlink()

    with TestClient(app) as client:
        res = client.get("/tickets/101")
        assert res.status_code == 200
        assert res.json()["assignee_id"] == "a02"
        assert golden.exists()


def test_reset_rotates_episode_id_and_restores_state(isolated_env: tuple[Path, Path]) -> None:
    with TestClient(app) as client:
        initial_health = client.get("/health").json()
        initial_ep = initial_health["episode_id"]
        assert initial_ep

        # Mutate ticket 101
        patch_res = client.patch("/tickets/101", json={"assignee_id": "a02"})
        assert patch_res.status_code == 200
        assert client.get("/tickets/101").json()["assignee_id"] == "a02"

        # Reset rotates episode_id and restores 101 -> a05
        reset_res = client.post("/env/reset")
        assert reset_res.status_code == 200
        new_ep = reset_res.json()["episode_id"]
        assert new_ep
        assert new_ep != initial_ep

        state = client.get("/env/state").json()
        assert state["episode_id"] == new_ep
        assert client.get("/health").json()["episode_id"] == new_ep
        assert client.get("/tickets/101").json()["assignee_id"] == "a05"


def test_eval_lock_blocks_unauthorized_reset_with_409(isolated_env: tuple[Path, Path]) -> None:
    _golden, active = isolated_env
    lock_file = active.parent / ".eval_lock.json"

    with TestClient(app) as client:
        lock_res = client.post("/eval/lock", json={"mode": "live", "model": "test-model"})
        assert lock_res.status_code == 200
        eval_token = lock_res.json()["eval_token"]

        # Reset without token must return 409 Conflict
        blocked = client.post("/env/reset")
        assert blocked.status_code == 409

        # Reset with wrong token must return 409 Conflict
        wrong = client.post("/env/reset", headers={"X-Eval-Token": "wrong-token"})
        assert wrong.status_code == 409

        # Reset with valid eval_token succeeds
        allowed = client.post("/env/reset", headers={"X-Eval-Token": eval_token})
        assert allowed.status_code == 200

        # Unlock restores normal resets
        unlock_res = client.post("/eval/unlock", headers={"X-Eval-Token": eval_token})
        assert unlock_res.status_code == 200
        assert client.post("/env/reset").status_code == 200

        # Stale lock past TTL is auto-cleared
        lock_file.write_text(
            json.dumps(
                {
                    "eval_token": "stale",
                    "mode": "live",
                    "model": "old",
                    "pid": 999999,
                    "acquired_at": time.time() - 3600,
                    "ttl_seconds": 60,
                }
            ),
            encoding="utf-8",
        )
        assert client.post("/env/reset").status_code == 200


def test_runner_flags_mid_task_episode_reset(
    isolated_env: tuple[Path, Path], tmp_path: Path
) -> None:
    class _FakeResp:
        def __init__(self, payload: dict, status_code: int = 200) -> None:
            self._payload = payload
            self.status_code = status_code
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

        def raise_for_status(self) -> None:
            return None

    with patch("runner.run_eval.requests.Session.post") as mock_post, patch(
        "runner.run_eval.requests.Session.get"
    ) as mock_get, patch("runner.run_eval._run_mock_trajectory"):
        def _post_side_effect(url: str, **_kwargs):
            if url.endswith("/eval/lock"):
                return _FakeResp({"eval_token": "tok-1"})
            if url.endswith("/env/reset"):
                return _FakeResp({"reset_ms": 1.2, "episode_id": "ep-initial"})
            return _FakeResp({"status": "unlocked"})

        mock_post.side_effect = _post_side_effect
        mock_get.return_value = _FakeResp({"episode_id": "ep-changed-mid-task"})

        report = run_benchmark(
            mode="mock",
            base_url="http://127.0.0.1:8000",
            output_path=tmp_path / "latest_run.json",
        )

    assert len(report["tasks"]) == 8
    for task in report["tasks"]:
        assert task["env_error"] == "episode_reset_mid_task"
        assert task["reward"] == 0
        assert task["passed"] is False


def test_groq_tool_definitions_allow_null_optional_params() -> None:
    groq_tools = {t["function"]["name"]: t["function"]["parameters"] for t in _groq_tool_definitions()}
    list_props = groq_tools["list_tickets"]["properties"]
    assert list_props["tag"]["type"] == ["string", "null"]
    assert list_props["status"]["type"] == ["string", "null"]
    assert groq_tools["update_ticket"]["properties"]["ticket_id"]["type"] == "integer"
    assert groq_tools["update_ticket"]["properties"]["tags"]["type"] == ["array", "null"]

    with patch.object(EnvironmentToolbox, "list_tickets", return_value=[]) as mock_list:
        tb = EnvironmentToolbox("http://127.0.0.1:8000")
        _dispatch_tool(tb, "list_tickets", {"status": "open", "customer_tier": "enterprise", "tag": None})
        mock_list.assert_called_once_with(status="open", customer_tier="enterprise")
