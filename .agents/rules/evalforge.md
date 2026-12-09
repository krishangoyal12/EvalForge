# EvalForge — Project Architecture & Constraints

Build a working, containerized RL Environment & Agent Evaluation Harness matching this exact stack:
- **Backend & Harness:** Python 3.11+, FastAPI, raw `sqlite3` (no ORM, so file-level DB snapshots are instant), Pytest
- **Frontend Dashboard:** Next.js (App Router), TypeScript, Tailwind CSS
- **Infrastructure:** Docker, `docker-compose.yml`

## Required Components
1. **Simulated B2B Environment (`backend/`):**
   - A Support Ticket Tracker REST API (`/tickets`, `/agents`, `/stats`) backed by `data/active.db`.
   - `backend/seed.py`: Generates a clean baseline `data/golden.db` with 6 support agents (some active, some `on_leave`) and 20 realistic tickets (varied priorities `P0`–`P3`, statuses, SLA deadlines, and duplicate entries).
   - `POST /env/reset`: Overwrites `data/active.db` with `data/golden.db` using `shutil.copy2`, measures elapsed time with `time.perf_counter()`, and returns `{"status": "reset", "reset_ms": <float>}` (target <50ms).

2. **Benchmark Tasks & Deterministic Verifiers (`evals/`):**
   - `evals/tasks.json`: 6 multi-step B2B workflows (e.g., reassigning overdue P0 tickets from `on_leave` agents to the active agent with the fewest open tickets; closing duplicate tickets while preserving the oldest ticket ID).
   - `evals/test_verifiers.py`: Deterministic `pytest` checks that query `data/active.db` directly after an agent rollout to return a binary reward (`1` if all state assertions pass, `0` otherwise) plus a clear diff of expected vs. actual DB state. Never use LLM-as-a-judge.

3. **Agent Runner (`runner/`):**
   - `runner/run_eval.py`: Runs an LLM agent (using `google-genai` or `groq` tool-calling, plus a `--mock` mode so the pipeline is testable without API keys) across all tasks, calling `/env/reset` before each task, logging every tool call + latency, running the Pytest verifier, and writing results to `results/latest_run.json`.

4. **Benchmarking Dashboard (`frontend/`):**
   - Clean single-page Next.js + TypeScript UI reading `results/latest_run.json` (via a FastAPI `/results` endpoint) to display overall pass rate, average task latency, DB reset speed, and an expandable step-by-step tool-call trajectory viewer for each task.

5. **Containerization & Docs:**
   - Root `Dockerfile` and `docker-compose.yml` running both backend and frontend cleanly.
   - Crisp `README.md` with an ASCII/Mermaid architecture diagram, quickstart (`docker compose up --build`), and actual benchmark numbers from a real run.

6. **Living Architecture & Interview Study Guide (`docs/STUDY_GUIDE.md`):**
   - Maintain `docs/STUDY_GUIDE.md` incrementally alongside every implementation step (update it after Phase 1 and again after Phase 2).
   - Write it in clear, first-principles engineering prose designed for rapid interview prep, covering:
     1. **System Architecture & Execution Lifecycle:** Step-by-step walkthrough of how `/env/reset`, tool-calling rollouts, deterministic Pytest verifiers, `results/latest_run.json`, and the Next.js dashboard interact.
     2. **Engineering Decisions & Trade-offs ("Why X over Y"):**
        - File-level `shutil.copy2` SQLite snapshots vs. SQL transactions or full container restarts (latency vs. isolation trade-offs).
        - Deterministic Pytest DB-state assertions vs. LLM-as-a-judge (eliminating reward hacking and grading variance in RL).
        - Raw `sqlite3` vs. ORMs like SQLAlchemy (zero abstraction overhead, direct row/schema diffing).
        - Docker sandboxing for untrusted agent tool execution.
     3. **Module-by-Module Code Walkthrough:** Exact explanation of `seed.py`, `main.py`, `tasks.json`, `test_verifiers.py`, `run_eval.py`, and the Next.js frontend—what each file does, key data structures, and edge cases handled.
     4. **60-Second Project Pitch & Tough Follow-Up Q&A:** A concise 60-second explanation plus answers to 6–8 deep-dive questions an interviewer will ask (e.g., scaling from 1 rollout to 1,000 parallel workers, handling non-DB side effects, preventing partial-credit reward hacking, and extending to multi-turn browser/terminal environments).