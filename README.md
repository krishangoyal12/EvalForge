# EvalForge — Containerized RL Environment & Deterministic Agent Evaluation Harness

**EvalForge** is a containerized reinforcement-learning (RL) environment and deterministic evaluation harness for multi-step B2B tool-calling agents. It simulates a Support Ticket Operations backend backed by raw `sqlite3` (`PRAGMA journal_mode=DELETE`), pairs it with **single-digit-millisecond file-level snapshot resets** (`golden.db` -> `active.db`), grades rollouts with **deterministic SQLite state verifiers** (Pytest, zero LLM-as-a-judge), and visualizes trajectories, state diffs, and multi-model leaderboards in a Next.js dashboard.

---

## Why EvalForge?

Evaluating AI agents on real tool-use workflows typically breaks in three places:
1. **Slow environment resets:** Restarting Docker containers or re-migrating databases between tasks takes seconds per rollout. EvalForge uses short-lived raw `sqlite3` connections in `DELETE` journal mode (`0` WAL/SHM sidecars), so `POST /env/reset` overwrites `active.db` from `golden.db` via `shutil.copy2` in **~5–7 ms**.
2. **Non-deterministic grading ("LLM-as-a-judge"):** Model graders hallucinate partial credit or fall for persuasive agent text. EvalForge's verifiers (`evals/test_verifiers.py`) inspect ground-truth rows in `tickets` and `audit_logs` directly to emit a strict binary reward (`1` or `0`) plus a structured field-level `diff`.
3. **Opaque failure modes:** When an agent misses 1 of 2 tickets or forgets a required tag, EvalForge logs every HTTP tool step (`arguments`, `status_code`, `response_summary`, `latency_ms`) alongside expected vs. actual DB diffs in `results/latest_run.json` and archives every run to `results/runs/`.

---

## System Architecture

```mermaid
flowchart LR
    G["data/golden.db (Baseline Snapshot)"] -->|"POST /env/reset via shutil.copy2"| A["data/active.db (DELETE journal mode)"]
    R["runner/run_eval.py (--mock or --live)"] -->|"HTTP Tool Calls"| B["backend/main.py (FastAPI :8000)"]
    B <-->|"Short-lived sqlite3 queries"| A
    V["evals/test_verifiers.py (Pytest SQL Assertions)"] -->|"Direct SQLite Inspection"| A
    R -->|"verify_task()"| V
    R -->|"Writes telemetry & diffs"| L["results/latest_run.json & results/runs/"]
    B -->|"GET /results, /runs, POST /eval/run"| L
    F["frontend/ (Next.js Dashboard :3000)"] -->|"/api/* rewrite proxy"| B
```

## Rollout Execution Lifecycle

```mermaid
sequenceDiagram
    participant Runner as Rollout Runner / UI Trigger
    participant API as FastAPI Backend (:8000)
    participant DB as SQLite (golden.db / active.db)
    participant Verifier as Pytest SQL Verifier

    loop For each task (task_01 .. task_08)
        Runner->>API: POST /env/reset (X-EvalForge-Internal: 1)
        API->>DB: shutil.copy2(golden.db, active.db)
        API-->>Runner: {"status": "reset", "reset_ms": 5.28}

        loop Agent multi-turn tool loop
            Runner->>API: GET /agents, GET /tickets, PATCH /tickets/{id}, POST /escalate
            API->>DB: Execute query + append audit_logs
            API-->>Runner: JSON state response
        end

        Runner->>Verifier: verify_task(task_id, data/active.db)
        Verifier->>DB: Inspect tickets + audit_logs
        Verifier-->>Runner: reward (1 or 0) + checks + diff
    end

    Runner->>Runner: Save results/latest_run.json & archive to results/runs/
```

---

## Directory Structure

```text
EvalForge/
├── backend/
│   ├── database.py          # Short-lived sqlite3 context manager (journal_mode=DELETE)
│   ├── seed.py              # Deterministic generator for data/golden.db & data/active.db
│   └── main.py              # FastAPI server (/agents, /tickets, /stats, /results, /runs, /eval/run, /env/reset)
├── evals/
│   ├── tasks.json           # 8 multi-step B2B support workflows (easy, medium, hard)
│   └── test_verifiers.py    # Deterministic SQLite DB-state verifiers + standalone Pytest suite
├── runner/
│   └── run_eval.py          # Rollout runner (--mode mock / --mode live) + run archiver
├── frontend/                # Next.js 15 (App Router) + TypeScript + Tailwind CSS dashboard
├── data/                    # golden.db and active.db (gitignored)
├── results/                 # latest_run.json + runs/ archive
├── docs/
│   └── STUDY_GUIDE.md       # First-principles architecture, trade-offs & interview Q&A
├── Dockerfile.backend
├── Dockerfile.frontend
├── docker-compose.yml
├── requirements.txt
└── README.md
```

---

## Setup & Usage

### Option 1: Docker Hub Pre-Built Images (No Codebase Needed)

> **Prerequisites:** [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Docker Engine + Compose plugin).

1. Create an empty folder and save this `docker-compose.yml`:
   ```yaml
   services:
     backend:
       image: krishangoyal12/evalforge-backend:latest
       ports:
         - "8000:8000"
       volumes:
         - ./data:/app/data
         - ./results:/app/results
       environment:
         - DB_PATH=/app/data/active.db
         - GOLDEN_DB_PATH=/app/data/golden.db
         - RESULTS_PATH=/app/results/latest_run.json
       healthcheck:
         test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"]
         interval: 10s
         timeout: 5s
         retries: 5

     frontend:
       image: krishangoyal12/evalforge-frontend:latest
       ports:
         - "3000:3000"
       environment:
         - BACKEND_URL=http://backend:8000
       depends_on:
         backend:
           condition: service_healthy
   ```
2. *(Optional, for `--mode live`)* Create a `.env` file next to `docker-compose.yml`:
   ```env
   GROQ_API_KEY=your_groq_api_key_here
   GROQ_MODEL=openai/gpt-oss-120b
   ```
3. Pull and start:
   ```bash
   docker compose up -d
   ```
   Open **http://localhost:3000** (or **http://localhost:8000/docs** for Swagger UI). Use the **Run Benchmark** button in the dashboard or run `docker compose exec backend python runner/run_eval.py --mode mock --base-url http://127.0.0.1:8000`.

---

### Option 2: Docker Compose from Source (Recommended for Contributors)

> **Prerequisites:** [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Docker Engine + Compose plugin).

1. **Optional — configure API keys for `--mode live`:**
   Create/edit `.env` in the repository root:
   ```env
   GROQ_API_KEY=your_groq_api_key_here
   GROQ_MODEL=openai/gpt-oss-120b

   # Or use Google Gemini instead:
   # GEMINI_API_KEY=your_gemini_api_key_here
   # GEMINI_MODEL=gemini-3.5-flash-lite
   ```

2. **Build and launch both services:**
   ```bash
   docker compose up --build
   ```
   - **Next.js Dashboard:** http://localhost:3000
   - **FastAPI Backend & Swagger Docs:** http://localhost:8000/docs

   On startup, the `backend` container automatically seeds `data/golden.db` and `data/active.db` if missing, and mounts `./data` and `./results` from your host.

3. **Run benchmarks & tests inside Docker (or directly from the UI):**
   - **From the UI:** Select a preset (`Mock`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `llama-3.1-8b-instant`, `gemini-3.5-flash-lite`) and click **Run Benchmark**.
   - **From the CLI (in a second terminal):**
     ```bash
     # Mock mode (no API key required)
     docker compose exec backend python runner/run_eval.py --mode mock --base-url http://127.0.0.1:8000

     # Live LLM mode (reads .env)
     docker compose exec --env-file .env backend python runner/run_eval.py --mode live --base-url http://127.0.0.1:8000

     # Run deterministic Pytest verifier suite
     docker compose exec backend pytest -v
     ```

4. **Stop containers:**
   ```bash
   docker compose down
   ```

---

### Option 3: Local Development Setup (Windows / macOS / Linux)

> **Prerequisites:** Python 3.11+ and Node.js 20+.

#### 1. Backend & Python Environment
**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python backend/seed.py
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python backend/seed.py
```

#### 2. Run Deterministic Verifier Suite (`pytest`)
```bash
pytest -v
```
Runs `test_task_01` through `test_task_08` against isolated temporary copies of `data/golden.db`.

#### 3. Start the FastAPI Backend (Terminal 1)
```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

#### 4. Run Agent Rollouts (Terminal 2)
```bash
# Deterministic mock rollout (no API key required)
python runner/run_eval.py --mode mock --base-url http://127.0.0.1:8000

# Live LLM rollout (requires GROQ_API_KEY or GEMINI_API_KEY in .env)
python runner/run_eval.py --mode live --base-url http://127.0.0.1:8000

# Override model directly
python runner/run_eval.py --mode live --model openai/gpt-oss-20b
```

#### 5. Start the Next.js Dashboard (Terminal 3)
```bash
cd frontend
npm install
npm run dev
```
Open **http://localhost:3000**. *(Note: `frontend/dev.mjs` automatically handles Node 25+ `localStorage` SSR shims and clears stale production `.next` caches before launching dev mode.)*

---

## Benchmark Tasks (8 Workflows)

| Task ID | Difficulty | Workflow & Deterministic Verifier Invariants |
| :--- | :--- | :--- |
| `task_01_reassign_overdue_p0` | `medium` | Reassign all open overdue `P0` tickets (`101`, `102`, `103`) from `on_leave` agents (`a05`, `a06`) to the active agent with the fewest open tickets (`a02`). |
| `task_02_deduplicate_bugs` | `medium` | Find open duplicate tickets (`104`, `115`), close newer `115` with `duplicate_of=104`, and keep `104` open. |
| `task_03_escalate_enterprise_sla` | `easy` | Escalate open `enterprise` tickets with `sla_hours_remaining <= 4` (`106`, `107`) to `P0` and append tag `"sla-breach-risk"`. |
| `task_04_rebalance_overloaded_agent` | `hard` | Move overloaded `a01`'s (`5/3`) open `P3` tickets (`112`, `113`) to the active agent with the largest free capacity (`a04`, 4 free slots). |
| `task_05_close_stale_starter_tickets` | `easy` | Close open `starter` `P3` tickets with `sla_hours_remaining < -48` (`112`, `113`) and append tag `"stale-cleanup"`. |
| `task_06_triage_security_incidents` | `medium` | Escalate all open `"security"` tickets (`116`, `117`) to `P0` and assign them to Security Lead `a03`. |
| `task_07_capacity_aware_routing` | `hard` | Reassign overdue `P0` tickets (`101`, `102`, `103`) across active agents while enforcing `<= 2` open `P0`s per agent and `open_ticket_count <= max_capacity`. |
| `task_08_enterprise_overload_handoff` | `hard` | Escalate at-risk `enterprise` tickets (`106`, `107`) to `P0` + `"sla-breach-risk"`, and hand off `106` from overloaded `a01` to an active agent with available capacity. |

---

## API Reference (`backend/main.py`)

| Method & Endpoint | Description |
| :--- | :--- |
| `GET /health` | Health check (`{"status": "ok"}`). |
| `GET /agents` | Returns all 6 agents with computed `open_ticket_count` and `available_capacity`. |
| `GET /tickets` | Filters tickets by `status`, `priority`, `assignee_id`, `customer_tier`, and exact `tag`. |
| `GET /tickets/{ticket_id}` | Returns a single ticket and its ordered `audit_logs`. |
| `PATCH /tickets/{ticket_id}` | Updates fields (`status`, `priority`, `assignee_id`, `duplicate_of`, `tags`) and appends an `audit_logs` record. |
| `POST /tickets/{ticket_id}/escalate` | Escalates ticket to `P0`, adds `"escalated"` tag, and appends an `audit_logs` record. |
| `GET /stats` | Queue summary by status, priority, overdue count, and agent load. |
| `GET /results` | Returns `results/latest_run.json`. |
| `GET /runs` / `GET /runs/{run_id}` | Lists and retrieves archived runs from `results/runs/`. |
| `POST /eval/run` / `GET /eval/status` | Triggers a background `mock` or `live` rollout and reports run status. |
| `POST /env/reset` | Copies `golden.db` over `active.db` (`409 Conflict` if an external caller resets during an active eval run). |

---

## Verified Benchmark Results (`--mode mock`, `results/latest_run.json`)

- **Run ID:** `2026-12-09T17-37-58Z_mock_deterministic-mock-agent-v1`
- **Overall Pass Rate:** **75.0% (6/8)** *(Tasks 1–4, 7–8 pass; Tasks 5–6 intentionally demonstrate partial-mutation failure diffs)*
- **Mean Task Latency:** **116.110 ms**
- **Mean DB Snapshot Reset:** **5.281 ms** (target `<50 ms`)
- **Total Tool Calls:** **34 steps**
- **Pytest Verifier Suite:** **8/8 passed** (`pytest -v`)

For deep-dive engineering notes, trade-offs, and interview Q&A, see [docs/STUDY_GUIDE.md](file:///C:/Users/krish/Downloads/Projects/EvalForge/docs/STUDY_GUIDE.md).
