"""Agent rollout runner (--mode mock / --mode live) writing results/latest_run.json."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.database import PROJECT_ROOT, get_db_path
from evals.test_verifiers import verify_task

load_dotenv()

TASKS_PATH = PROJECT_ROOT / "evals" / "tasks.json"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "results" / "latest_run.json"


class EnvironmentToolbox:
    """HTTP tool wrapper around the FastAPI B2B environment, recording step latencies."""

    def __init__(
        self,
        base_url: str,
        session: requests.Session | None = None,
        eval_token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.eval_token = eval_token
        self.steps: list[dict[str, Any]] = []

    def reset_env(self) -> tuple[float, str | None]:
        headers = {"X-Eval-Token": self.eval_token} if self.eval_token else {}
        resp = self.session.post(
            f"{self.base_url}/env/reset",
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return float(data["reset_ms"]), data.get("episode_id")

    def get_env_state(self) -> dict[str, Any]:
        resp = self.session.get(f"{self.base_url}/env/state", timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _call(
        self,
        method: str,
        path: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        start = time.perf_counter()
        resp = self.session.request(
            method,
            f"{self.base_url}{path}",
            params=params,
            json=json_body,
            timeout=15,
        )
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)

        try:
            payload = resp.json()
        except ValueError:
            payload = {"raw": resp.text}

        if isinstance(payload, list):
            summary = f"HTTP {resp.status_code}: returned {len(payload)} items"
        elif isinstance(payload, dict):
            if "id" in payload:
                summary = (
                    f"HTTP {resp.status_code}: ticket #{payload['id']} "
                    f"status={payload.get('status')} priority={payload.get('priority')} "
                    f"assignee={payload.get('assignee_id')} tags={payload.get('tags')}"
                )
            else:
                summary = f"HTTP {resp.status_code}: {json.dumps(payload)[:160]}"
        else:
            summary = f"HTTP {resp.status_code}"

        self.steps.append(
            {
                "step": len(self.steps) + 1,
                "tool_name": tool_name,
                "arguments": arguments,
                "status_code": resp.status_code,
                "response_summary": summary,
                "latency_ms": latency_ms,
            }
        )
        resp.raise_for_status()
        return payload

    def list_agents(self) -> list[dict[str, Any]]:
        return self._call("GET", "/agents", "list_agents", {})

    def list_tickets(
        self,
        status: str | None = None,
        priority: str | None = None,
        assignee_id: str | None = None,
        customer_tier: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        args = {
            k: v
            for k, v in {
                "status": status,
                "priority": priority,
                "assignee_id": assignee_id,
                "customer_tier": customer_tier,
                "tag": tag,
            }.items()
            if v is not None
        }
        return self._call("GET", "/tickets", "list_tickets", args, params=args)

    def get_ticket(self, ticket_id: int) -> dict[str, Any]:
        return self._call("GET", f"/tickets/{ticket_id}", "get_ticket", {"ticket_id": ticket_id})

    def update_ticket(
        self,
        ticket_id: int,
        status: str | None = None,
        priority: str | None = None,
        assignee_id: str | None = None,
        duplicate_of: int | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        body = {
            k: v
            for k, v in {
                "status": status,
                "priority": priority,
                "assignee_id": assignee_id,
                "duplicate_of": duplicate_of,
                "tags": tags,
            }.items()
            if v is not None
        }
        return self._call(
            "PATCH",
            f"/tickets/{ticket_id}",
            "update_ticket",
            {"ticket_id": ticket_id, **body},
            json_body=body,
        )

    def escalate_ticket(self, ticket_id: int) -> dict[str, Any]:
        return self._call(
            "POST",
            f"/tickets/{ticket_id}/escalate",
            "escalate_ticket",
            {"ticket_id": ticket_id},
        )


def _run_mock_trajectory(task_id: str, tools: EnvironmentToolbox) -> None:
    """Execute deterministic HTTP trajectories (4 pass, 2 realistic partial-failure cases)."""
    if task_id == "task_01_reassign_overdue_p0":
        agents = tools.list_agents()
        on_leave_ids = {a["id"] for a in agents if a["status"] == "on_leave"}
        active_agents = [a for a in agents if a["status"] == "active"]
        target_agent = min(active_agents, key=lambda a: a["open_ticket_count"])["id"]

        p0_open = tools.list_tickets(status="open", priority="P0")
        overdue_on_leave = [
            t
            for t in p0_open
            if t["sla_hours_remaining"] < 0 and t["assignee_id"] in on_leave_ids
        ]
        for ticket in overdue_on_leave:
            tools.update_ticket(ticket["id"], assignee_id=target_agent)

    elif task_id == "task_02_deduplicate_bugs":
        open_tickets = tools.list_tickets(status="open")
        by_title: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ticket in open_tickets:
            by_title[ticket["title"]].append(ticket)

        for group in by_title.values():
            if len(group) > 1:
                ordered = sorted(group, key=lambda t: t["created_at"])
                canonical_id = ordered[0]["id"]
                for dup in ordered[1:]:
                    tools.update_ticket(
                        dup["id"],
                        status="closed",
                        duplicate_of=canonical_id,
                    )

    elif task_id == "task_03_escalate_enterprise_sla":
        enterprise_open = tools.list_tickets(status="open", customer_tier="enterprise")
        at_risk = [t for t in enterprise_open if t["sla_hours_remaining"] <= 4]
        for ticket in at_risk:
            escalated = tools.escalate_ticket(ticket["id"])
            tags = list(escalated["tags"])
            if "sla-breach-risk" not in tags:
                tags.append("sla-breach-risk")
            tools.update_ticket(ticket["id"], tags=tags)

    elif task_id == "task_04_rebalance_overloaded_agent":
        agents = tools.list_agents()
        overloaded = [
            a for a in agents if a["status"] == "active" and a["open_ticket_count"] > a["max_capacity"]
        ]
        target_agent = max(
            (a for a in agents if a["status"] == "active"),
            key=lambda a: a["available_capacity"],
        )["id"]

        for agent in overloaded:
            p3_tickets = tools.list_tickets(
                status="open", assignee_id=agent["id"], priority="P3"
            )
            for ticket in p3_tickets:
                tools.update_ticket(ticket["id"], assignee_id=target_agent)

    elif task_id == "task_05_close_stale_starter_tickets":
        # Intentional realistic miss: closes 112 & 113, forgets 'stale-cleanup' tag.
        starter_p3 = tools.list_tickets(
            status="open", customer_tier="starter", priority="P3"
        )
        stale = [t for t in starter_p3 if t["sla_hours_remaining"] < -48]
        for ticket in stale:
            tools.update_ticket(ticket["id"], status="closed")

    elif task_id == "task_06_triage_security_incidents":
        # Intentional realistic miss: escalates/routes 116 to Security Lead a03, misses 117.
        agents = tools.list_agents()
        sec_lead = next(
            (a["id"] for a in agents if a["role"] == "Security Lead" and a["status"] == "active"),
            "a03",
        )
        sec_tickets = tools.list_tickets(status="open", tag="security")
        if sec_tickets:
            first = sec_tickets[0]
            tools.escalate_ticket(first["id"])
            tools.update_ticket(first["id"], assignee_id=sec_lead)

    elif task_id == "task_07_capacity_aware_routing":
        agents = tools.list_agents()
        on_leave_ids = {a["id"] for a in agents if a["status"] == "on_leave"}
        active_agents = sorted(
            [a for a in agents if a["status"] == "active" and a["available_capacity"] > 0],
            key=lambda a: a["available_capacity"],
            reverse=True,
        )
        p0_open = tools.list_tickets(status="open", priority="P0")
        targets = [t for t in p0_open if t["sla_hours_remaining"] < 0 and t["assignee_id"] in on_leave_ids]
        # Distribute round-robin / max 2 P0 per agent
        p0_assigned: dict[str, int] = defaultdict(int)
        for ticket in targets:
            for agent in active_agents:
                aid = agent["id"]
                if p0_assigned[aid] < 2 and agent["available_capacity"] > 0:
                    tools.update_ticket(ticket["id"], assignee_id=aid)
                    p0_assigned[aid] += 1
                    agent["available_capacity"] -= 1
                    break

    elif task_id == "task_08_enterprise_overload_handoff":
        agents = tools.list_agents()
        overloaded_ids = {
            a["id"] for a in agents if a["open_ticket_count"] > a["max_capacity"]
        }
        best_target = max(
            (a for a in agents if a["status"] == "active"),
            key=lambda a: a["available_capacity"],
        )["id"]
        enterprise_open = tools.list_tickets(status="open", customer_tier="enterprise")
        at_risk = [t for t in enterprise_open if t["sla_hours_remaining"] <= 4]
        for ticket in at_risk:
            escalated = tools.escalate_ticket(ticket["id"])
            tags = list(escalated["tags"])
            if "sla-breach-risk" not in tags:
                tags.append("sla-breach-risk")
            patch_kwargs: dict[str, Any] = {"tags": tags}
            if ticket["assignee_id"] in overloaded_ids:
                patch_kwargs["assignee_id"] = best_target
            tools.update_ticket(ticket["id"], **patch_kwargs)

    else:
        raise ValueError(f"Unsupported task_id: {task_id}")


def _dispatch_tool(tools: EnvironmentToolbox, name: str, args: dict[str, Any]) -> Any:
    cleaned = {k: v for k, v in args.items() if v is not None}
    if name == "list_agents":
        return tools.list_agents()
    if name == "list_tickets":
        return tools.list_tickets(**cleaned)
    if name == "get_ticket":
        return tools.get_ticket(int(cleaned["ticket_id"]))
    if name == "update_ticket":
        return tools.update_ticket(**cleaned)
    if name == "escalate_ticket":
        return tools.escalate_ticket(int(cleaned["ticket_id"]))
    raise ValueError(f"Unknown tool: {name}")


def _groq_tool_definitions() -> list[dict[str, Any]]:
    """Return OpenAI/Groq tool schemas allowing null on optional parameters."""
    groq_tools: list[dict[str, Any]] = []
    for tool_def in TOOL_DEFINITIONS:
        cloned = json.loads(json.dumps(tool_def))
        params = cloned.get("parameters", {})
        required = set(params.get("required", []))
        for prop_name, prop_schema in params.get("properties", {}).items():
            if prop_name not in required and isinstance(prop_schema.get("type"), str):
                prop_schema["type"] = [prop_schema["type"], "null"]
        groq_tools.append({"type": "function", "function": cloned})
    return groq_tools


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_agents",
        "description": "List all support agents with status, max_capacity, open_ticket_count, and available_capacity.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "list_tickets",
        "description": "List tickets with optional exact filters.",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Filter by 'open' or 'closed'."},
                "priority": {"type": "string", "description": "Filter by P0, P1, P2, or P3."},
                "assignee_id": {"type": "string", "description": "Filter by agent ID (e.g. a01)."},
                "customer_tier": {"type": "string", "description": "Filter by starter, growth, pro, or enterprise."},
                "tag": {"type": "string", "description": "Filter by exact tag membership."},
            },
        },
    },
    {
        "name": "get_ticket",
        "description": "Fetch a single ticket and its audit logs by ID.",
        "parameters": {
            "type": "object",
            "properties": {"ticket_id": {"type": "integer"}},
            "required": ["ticket_id"],
        },
    },
    {
        "name": "update_ticket",
        "description": "Patch fields on a ticket (status, priority, assignee_id, duplicate_of, tags).",
        "parameters": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "integer"},
                "status": {"type": "string"},
                "priority": {"type": "string"},
                "assignee_id": {"type": "string"},
                "duplicate_of": {"type": "integer"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["ticket_id"],
        },
    },
    {
        "name": "escalate_ticket",
        "description": "Escalate a ticket to priority P0 and append the 'escalated' tag.",
        "parameters": {
            "type": "object",
            "properties": {"ticket_id": {"type": "integer"}},
            "required": ["ticket_id"],
        },
    },
]

SYSTEM_INSTRUCTION = (
    "You are an autonomous B2B support operations agent. "
    "Use the provided tools to inspect the environment and execute every requirement of the task accurately. "
    "Omit any optional tool parameters you are not filtering or updating (do not pass null). "
    "Verify your changes before finishing."
)


def _run_live_gemini(prompt: str, tools: EnvironmentToolbox, model: str) -> None:
    from google import genai
    from google.genai import errors, types

    client = genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(api_version="v1beta"),
    )
    declarations = [
        types.FunctionDeclaration(
            name=t["name"],
            description=t["description"],
            parameters=t["parameters"],
        )
        for t in TOOL_DEFINITIONS
    ]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=[types.Tool(function_declarations=declarations)],
        temperature=0.0,
    )
    contents: list[Any] = [prompt]

    for _ in range(15):
        response = None
        for retry in range(3):
            try:
                response = client.models.generate_content(
                    model=model, contents=contents, config=config
                )
                break
            except errors.APIError as exc:
                if retry == 2 or exc.code not in (429, 500, 503):
                    raise
                time.sleep(3.0 * (retry + 1))

        assert response is not None
        function_calls = getattr(response, "function_calls", None) or []
        if not function_calls:
            break

        contents.append(response.candidates[0].content)
        fn_responses = []
        for fc in function_calls:
            args = dict(fc.args) if fc.args else {}
            try:
                result = _dispatch_tool(tools, fc.name, args)
            except Exception as exc:
                result = {"error": str(exc)}
            fn_responses.append(
                types.Part.from_function_response(name=fc.name, response={"result": result})
            )
        contents.append(types.Content(role="user", parts=fn_responses))


def _run_live_groq(prompt: str, tools: EnvironmentToolbox, model: str) -> None:
    import re
    from groq import BadRequestError, Groq, RateLimitError

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    groq_tools = _groq_tool_definitions()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_INSTRUCTION},
        {"role": "user", "content": prompt},
    ]

    for _ in range(15):
        response = None
        for retry in range(3):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=groq_tools,
                    tool_choice="auto",
                    temperature=0.0,
                )
                break
            except BadRequestError as exc:
                err_str = str(exc)
                if retry == 2 or (
                    "tool_use_failed" not in err_str and "output_parse_failed" not in err_str
                ):
                    raise
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous response failed validation ({err_str[:220]}). "
                            "Continue using valid JSON tool calls (omitting null fields), or finish if all updates are complete."
                        ),
                    }
                )
            except RateLimitError as exc:
                msg_text = str(exc)
                if "tokens per day" in msg_text.lower() or retry == 2:
                    raise
                match = re.search(r"try again in (\d+(?:\.\d+)?)s", msg_text)
                wait_sec = float(match.group(1)) if match else 5.0
                if wait_sec > 15.0:
                    raise
                time.sleep(wait_sec + 0.5)

        assert response is not None
        msg = response.choices[0].message
        tool_calls = msg.tool_calls or []
        if not tool_calls:
            break

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
        )
        for tc in tool_calls:
            args = json.loads(tc.function.arguments or "{}")
            try:
                result = _dispatch_tool(tools, tc.function.name, args)
            except Exception as exc:
                result = {"error": str(exc)}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result),
                }
            )


def _resolve_live_provider(model_override: str | None) -> tuple[str, str]:
    if model_override:
        if model_override.startswith("gemini"):
            if not os.getenv("GEMINI_API_KEY"):
                raise RuntimeError("GEMINI_API_KEY must be set to run Gemini models.")
            return "gemini", model_override
        if not os.getenv("GROQ_API_KEY"):
            raise RuntimeError("GROQ_API_KEY must be set to run Groq models.")
        return "groq", model_override

    if os.getenv("GEMINI_API_KEY"):
        return "gemini", os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    if os.getenv("GROQ_API_KEY"):
        return "groq", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    raise RuntimeError("Live mode requires GEMINI_API_KEY or GROQ_API_KEY to be set.")


def run_benchmark(
    mode: str = "mock",
    base_url: str = "http://127.0.0.1:8000",
    model_override: str | None = None,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    eval_token: str | None = None,
) -> dict[str, Any]:
    tasks = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    db_path = get_db_path()
    base = base_url.rstrip("/")

    if mode == "live":
        provider, model_name = _resolve_live_provider(model_override)
    else:
        provider, model_name = "mock", model_override or "deterministic-mock-agent-v1"

    session = requests.Session()
    owned_lock_token: str | None = None
    if eval_token is None:
        lock_resp = session.post(
            f"{base}/eval/lock",
            json={"mode": mode, "model": model_name},
            timeout=15,
        )
        lock_resp.raise_for_status()
        owned_lock_token = lock_resp.json()["eval_token"]
        eval_token = owned_lock_token

    task_results: list[dict[str, Any]] = []
    try:
        for task in tasks:
            task_record: dict[str, Any] | None = None
            for attempt in (1, 2):
                tools = EnvironmentToolbox(
                    base_url=base,
                    session=session,
                    eval_token=eval_token,
                )
                reset_ms, expected_episode_id = tools.reset_env()

                task_start = time.perf_counter()
                provider_error: str | None = None
                try:
                    if mode == "mock":
                        _run_mock_trajectory(task["id"], tools)
                    elif provider == "gemini":
                        _run_live_gemini(task["prompt"], tools, model_name)
                    else:
                        _run_live_groq(task["prompt"], tools, model_name)
                except Exception as exc:
                    err_text = str(exc)
                    if "rate_limit_exceeded" in err_text or "tokens per day" in err_text.lower():
                        raise
                    provider_error = err_text
                task_latency_ms = round((time.perf_counter() - task_start) * 1000.0, 3)

                current_episode_id = tools.get_env_state().get("episode_id")
                if expected_episode_id is not None and current_episode_id != expected_episode_id:
                    if attempt == 1:
                        continue
                    task_record = {
                        "task_id": task["id"],
                        "title": task["title"],
                        "difficulty": task["difficulty"],
                        "prompt": task["prompt"],
                        "passed": False,
                        "reward": 0,
                        "env_error": "episode_reset_mid_task",
                        "episode_id": expected_episode_id,
                        "reset_ms": round(reset_ms, 3),
                        "task_latency_ms": task_latency_ms,
                        "tool_calls": len(tools.steps),
                        "steps": tools.steps,
                        "verifier": {
                            "checks": [],
                            "diff": {
                                "env_error": {
                                    "expected": expected_episode_id,
                                    "actual": current_episode_id,
                                }
                            },
                        },
                    }
                    break

                verification = verify_task(task["id"], db_path=db_path)
                task_record = {
                    "task_id": task["id"],
                    "title": task["title"],
                    "difficulty": task["difficulty"],
                    "prompt": task["prompt"],
                    "passed": False if provider_error else verification["passed"],
                    "reward": 0 if provider_error else verification["reward"],
                    "env_error": f"provider_error: {provider_error}" if provider_error else None,
                    "episode_id": expected_episode_id,
                    "reset_ms": round(reset_ms, 3),
                    "task_latency_ms": task_latency_ms,
                    "tool_calls": len(tools.steps),
                    "steps": tools.steps,
                    "verifier": {
                        "checks": verification["checks"],
                        "diff": (
                            {**verification["diff"], "provider_error": provider_error}
                            if provider_error
                            else verification["diff"]
                        ),
                    },
                }
                break

            assert task_record is not None
            task_results.append(task_record)
    finally:
        if owned_lock_token is not None:
            try:
                session.post(
                    f"{base}/eval/unlock",
                    headers={"X-Eval-Token": owned_lock_token},
                    timeout=10,
                )
            except requests.RequestException:
                pass

    total_tasks = len(task_results)
    passed_tasks = sum(1 for r in task_results if r["passed"])
    pass_rate_pct = round((passed_tasks / total_tasks) * 100.0, 1) if total_tasks else 0.0
    avg_latency = (
        round(sum(r["task_latency_ms"] for r in task_results) / total_tasks, 3)
        if total_tasks
        else 0.0
    )
    avg_reset = (
        round(sum(r["reset_ms"] for r in task_results) / total_tasks, 3)
        if total_tasks
        else 0.0
    )
    total_tool_calls = sum(r["tool_calls"] for r in task_results)

    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    safe_ts = run_ts.replace(":", "-")
    safe_model = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in model_name)
    run_id = f"{safe_ts}_{mode}_{safe_model}"

    report = {
        "run_id": run_id,
        "run_timestamp": run_ts,
        "mode": mode,
        "model_name": model_name,
        "summary": {
            "total_tasks": total_tasks,
            "passed_tasks": passed_tasks,
            "pass_rate_pct": pass_rate_pct,
            "avg_task_latency_ms": avg_latency,
            "avg_reset_ms": avg_reset,
            "total_tool_calls": total_tool_calls,
        },
        "tasks": task_results,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(report, indent=2)
    output_path.write_text(serialized, encoding="utf-8")

    runs_dir = output_path.parent / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    (runs_dir / f"{run_id}.json").write_text(serialized, encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run EvalForge agent rollouts.")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model", default=None)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH))
    args = parser.parse_args()

    report = run_benchmark(
        mode=args.mode,
        base_url=args.base_url,
        model_override=args.model,
        output_path=Path(args.output),
    )
    summary = report["summary"]
    print(
        f"EvalForge run complete ({report['mode']} | {report['model_name']}): "
        f"{summary['passed_tasks']}/{summary['total_tasks']} passed ({summary['pass_rate_pct']}%), "
        f"avg reset {summary['avg_reset_ms']} ms, avg task latency {summary['avg_task_latency_ms']} ms"
    )


if __name__ == "__main__":
    main()
