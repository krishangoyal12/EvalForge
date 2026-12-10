"use client";

import { useCallback, useEffect, useState } from "react";

interface TrajectoryStep {
  step: number;
  tool_name: string;
  arguments: Record<string, unknown>;
  status_code: number;
  response_summary: string;
  latency_ms: number;
}

interface VerifierCheck {
  name: string;
  passed: boolean;
  expected: unknown;
  actual: unknown;
}

interface TaskResult {
  task_id: string;
  title: string;
  difficulty: string;
  prompt: string;
  passed: boolean;
  reward: number;
  reset_ms: number;
  task_latency_ms: number;
  tool_calls: number;
  steps: TrajectoryStep[];
  verifier: {
    checks: VerifierCheck[];
    diff: Record<string, { expected: unknown; actual: unknown }>;
  };
}

interface RunSummary {
  total_tasks: number;
  passed_tasks: number;
  pass_rate_pct: number;
  avg_task_latency_ms: number;
  avg_reset_ms: number;
  total_tool_calls: number;
}

interface RunReport {
  run_id?: string;
  status?: string;
  run_timestamp: string | null;
  mode: string | null;
  model_name: string | null;
  summary: RunSummary;
  tasks: TaskResult[];
}

interface ArchivedRun {
  run_id: string;
  run_timestamp: string;
  mode: string;
  model_name: string;
  summary: RunSummary;
}

const RUN_PRESETS = [
  { label: "Mock (Deterministic)", mode: "mock", model: "deterministic-mock-agent-v1" },
  { label: "Live: openai/gpt-oss-120b", mode: "live", model: "openai/gpt-oss-120b" },
  { label: "Live: openai/gpt-oss-20b", mode: "live", model: "openai/gpt-oss-20b" },
  { label: "Live: qwen/qwen3.8-27b", mode: "live", model: "qwen/qwen3.8-27b" },
  { label: "Live: gemini-flash-latest", mode: "live", model: "gemini-flash-latest" },
  { label: "Live: gemini-flash-lite-latest", mode: "live", model: "gemini-flash-lite-latest" },
];

const DIFFICULTY_STYLES: Record<string, string> = {
  easy: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  medium: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  hard: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

function formatIst(iso: string | null | undefined): string {
  if (!iso) return "n/a";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return (
    new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    }).format(date) + " IST"
  );
}

export default function DashboardPage() {
  const [report, setReport] = useState<RunReport | null>(null);
  const [runs, setRuns] = useState<ArchivedRun[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [selectedPresetIdx, setSelectedPresetIdx] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [resetting, setResetting] = useState<boolean>(false);
  const [lastResetMs, setLastResetMs] = useState<number | null>(null);
  const [evalRunning, setEvalRunning] = useState<boolean>(false);
  const [evalElapsedSec, setEvalElapsedSec] = useState<number>(0);
  const [activeRunMeta, setActiveRunMeta] = useState<{ mode: string; model: string } | null>(null);

  const fetchRuns = useCallback(async () => {
    try {
      const res = await fetch("/api/runs", { cache: "no-store" });
      if (res.ok) {
        const data: ArchivedRun[] = await res.json();
        setRuns(data);
      }
    } catch {
      // Non-fatal if runs endpoint is unavailable
    }
  }, []);

  const fetchResults = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/results", { cache: "no-store" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status} loading /api/results`);
      }
      const data: RunReport = await res.json();
      setReport(data);
      if (data.tasks.length > 0) {
        setSelectedTaskId((prev) =>
          prev && data.tasks.some((t) => t.task_id === prev)
            ? prev
            : data.tasks[0].task_id
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load benchmark results");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadArchivedRun = async (runId: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`/api/runs/${encodeURIComponent(runId)}`, {
        cache: "no-store",
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status} loading run ${runId}`);
      }
      const data: RunReport = await res.json();
      setReport(data);
      if (data.tasks.length > 0) {
        setSelectedTaskId((prev) =>
          prev && data.tasks.some((t) => t.task_id === prev)
            ? prev
            : data.tasks[0].task_id
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load archived run");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchResults();
    fetchRuns();
    // Check if an evaluation is already running on initial load
    fetch("/api/eval/status", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then((status) => {
        if (status?.running) {
          setEvalRunning(true);
          setActiveRunMeta({
            mode: status.mode ?? "live",
            model: status.model ?? "default",
          });
        }
      })
      .catch(() => {});
  }, [fetchResults, fetchRuns]);

  useEffect(() => {
    if (!evalRunning) {
      setEvalElapsedSec(0);
      return;
    }
    const timer = setInterval(() => {
      setEvalElapsedSec((s) => s + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [evalRunning]);

  useEffect(() => {
    if (!evalRunning) return;
    const interval = setInterval(async () => {
      try {
        const res = await fetch("/api/eval/status", { cache: "no-store" });
        if (!res.ok) return;
        const status: { running: boolean; last_error: string | null } = await res.json();
        if (!status.running) {
          setEvalRunning(false);
          setActiveRunMeta(null);
          await fetchResults();
          await fetchRuns();
          if (status.last_error) {
            setError(`Eval run failed: ${status.last_error}`);
          }
        }
      } catch {
        // Ignore transient poll errors
      }
    }, 1500);
    return () => clearInterval(interval);
  }, [evalRunning, fetchResults, fetchRuns]);

  const handleRunBenchmark = async () => {
    const preset = RUN_PRESETS[selectedPresetIdx] ?? RUN_PRESETS[0];
    setError(null);
    try {
      const res = await fetch("/api/eval/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: preset.mode, model: preset.model }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${res.status} starting benchmark`);
      }
      setActiveRunMeta({ mode: preset.mode, model: preset.model });
      setEvalElapsedSec(0);
      setEvalRunning(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start benchmark");
    }
  };

  const handleResetEnvironment = async () => {
    setResetting(true);
    setError(null);
    try {
      const res = await fetch("/api/env/reset", { method: "POST" });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${res.status} resetting environment`);
      }
      const data: { status: string; reset_ms: number } = await res.json();
      setLastResetMs(data.reset_ms);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Reset failed");
    } finally {
      setResetting(false);
    }
  };

  const selectedTask =
    report?.tasks.find((t) => t.task_id === selectedTaskId) ?? null;

  const summary = report?.summary ?? {
    total_tasks: 0,
    passed_tasks: 0,
    pass_rate_pct: 0,
    avg_task_latency_ms: 0,
    avg_reset_ms: 0,
    total_tool_calls: 0,
  };

  return (
    <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
      {/* Header Bar */}
      <header className="mb-6 flex flex-col gap-4 rounded-xl border border-slate-800 bg-slate-900/70 p-5 shadow-lg backdrop-blur lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full bg-cyan-400 shadow-[0_0_10px_#22d3ee]" />
            <h1 className="font-mono text-lg font-semibold tracking-tight text-slate-50 sm:text-xl">
              EvalForge // RL Environment &amp; Deterministic Eval Harness
            </h1>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-400">
            <span className="rounded-md border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 font-mono text-cyan-300">
              mode: {report?.mode ?? "n/a"}
            </span>
            <span className="rounded-md border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 font-mono text-slate-200">
              model: {report?.model_name ?? "none"}
            </span>
            {report?.run_timestamp && (
              <span className="font-mono text-slate-400">
                last run: {formatIst(report.run_timestamp)}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {lastResetMs !== null && (
            <span className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 font-mono text-xs text-emerald-300">
              Snapshot reset in {lastResetMs.toFixed(3)} ms
            </span>
          )}
          <select
            value={selectedPresetIdx}
            onChange={(e) => setSelectedPresetIdx(Number(e.target.value))}
            disabled={evalRunning}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-200 focus:border-cyan-500 focus:outline-none disabled:opacity-50"
          >
            {RUN_PRESETS.map((preset, idx) => (
              <option key={preset.label} value={idx}>
                {preset.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={handleRunBenchmark}
            disabled={evalRunning}
            className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
          >
            {evalRunning ? "Running Eval..." : "Run Benchmark"}
          </button>
          <button
            type="button"
            onClick={() => {
              fetchResults();
              fetchRuns();
            }}
            disabled={loading}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 transition hover:border-slate-600 hover:bg-slate-700 disabled:opacity-50"
          >
            Refresh
          </button>
          <button
            type="button"
            onClick={handleResetEnvironment}
            disabled={resetting || evalRunning}
            className="rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3.5 py-2 text-xs font-semibold text-cyan-200 shadow-sm transition hover:bg-cyan-500/25 disabled:opacity-50"
          >
            {resetting ? "Resetting..." : "Reset Env"}
          </button>
        </div>
      </header>

      {evalRunning && (
        <div className="mb-6 flex flex-col gap-2 rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-4 py-3.5 text-xs text-cyan-100 shadow-md sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3">
            <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-cyan-300 border-t-transparent" />
            <div>
              <span className="font-semibold text-cyan-200">
                Evaluation in progress
              </span>{" "}
              <span className="font-mono text-cyan-300">
                ({activeRunMeta?.mode ?? "live"} · {activeRunMeta?.model ?? "default"})
              </span>
              <p className="mt-0.5 text-[11px] text-cyan-200/80">
                Resetting SQLite snapshot between each task and executing multi-turn tool rollouts. Dashboard will auto-refresh on completion.
              </p>
            </div>
          </div>
          <span className="shrink-0 rounded-md border border-cyan-400/30 bg-slate-950/60 px-2.5 py-1 font-mono text-xs text-cyan-300">
            elapsed: {evalElapsedSec}s
          </span>
        </div>
      )}

      {error && (
        <div className="mb-6 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Model Leaderboard / Run History Strip */}
      {runs.length > 0 && (
        <section className="mb-6">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Model Leaderboard &amp; Archived Runs ({runs.length})
            </h2>
            <span className="text-[11px] text-slate-500">
              Click any run to inspect its trajectories
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {runs.slice(0, 8).map((run) => {
              const isActive = report?.run_id === run.run_id;
              return (
                <button
                  key={run.run_id}
                  type="button"
                  onClick={() => loadArchivedRun(run.run_id)}
                  className={`rounded-xl border p-3.5 text-left transition ${
                    isActive
                      ? "border-cyan-500/60 bg-cyan-500/10"
                      : "border-slate-800 bg-slate-900/50 hover:border-slate-700 hover:bg-slate-800/50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono text-xs font-semibold text-slate-100">
                      {run.model_name}
                    </span>
                    <span className="shrink-0 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-cyan-300">
                      {run.mode}
                    </span>
                  </div>
                  <div className="mt-2 flex items-baseline justify-between font-mono text-xs">
                    <span className="text-lg font-bold text-slate-50">
                      {run.summary.pass_rate_pct?.toFixed(1) ?? "0.0"}%
                    </span>
                    <span className="text-slate-400">
                      {run.summary.passed_tasks}/{run.summary.total_tasks} ·{" "}
                      {run.summary.total_tool_calls} steps
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-[10px] text-slate-500">
                    {run.summary.avg_task_latency_ms?.toFixed(1)} ms avg ·{" "}
                    {formatIst(run.run_timestamp)}
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {/* 4 KPI Cards */}
      <section className="mb-8 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Overall Pass Rate
          </p>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="font-mono text-3xl font-bold text-slate-50">
              {summary.pass_rate_pct.toFixed(1)}%
            </span>
            <span className="font-mono text-sm text-slate-400">
              ({summary.passed_tasks}/{summary.total_tasks})
            </span>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Mean Task Latency
          </p>
          <div className="mt-2 flex items-baseline gap-1.5">
            <span className="font-mono text-3xl font-bold text-slate-50">
              {summary.avg_task_latency_ms.toFixed(2)}
            </span>
            <span className="font-mono text-sm text-slate-400">ms</span>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Mean DB Snapshot Reset
          </p>
          <div className="mt-2 flex items-baseline gap-1.5">
            <span className="font-mono text-3xl font-bold text-cyan-300">
              {summary.avg_reset_ms.toFixed(3)}
            </span>
            <span className="font-mono text-sm text-slate-400">ms</span>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Total Tool Calls Executed
          </p>
          <div className="mt-2 flex items-baseline gap-1.5">
            <span className="font-mono text-3xl font-bold text-slate-50">
              {summary.total_tool_calls}
            </span>
            <span className="font-mono text-sm text-slate-400">steps</span>
          </div>
        </div>
      </section>

      {/* Main Split Grid: Results Table + Trajectory & Diff Inspector */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Benchmark Results Table */}
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/60 lg:col-span-7">
          <div className="border-b border-slate-800 px-5 py-4">
            <h2 className="text-sm font-semibold tracking-wide text-slate-100">
              Benchmark Rollout Results
            </h2>
            <p className="mt-0.5 text-xs text-slate-400">
              Click any task row to inspect tool-call trajectory and SQLite state diff.
            </p>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-slate-950/60 font-mono uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-3">Task</th>
                  <th className="px-3 py-3">Diff</th>
                  <th className="px-3 py-3">Status</th>
                  <th className="px-3 py-3 text-right">Reward</th>
                  <th className="px-3 py-3 text-right">Reset</th>
                  <th className="px-3 py-3 text-right">Latency</th>
                  <th className="px-4 py-3 text-right">Steps</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {loading && (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                      Loading benchmark results...
                    </td>
                  </tr>
                )}
                {!loading && (!report || report.tasks.length === 0) && (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                      No benchmark runs found. Click{" "}
                      <span className="font-semibold text-emerald-300">
                        Run Benchmark
                      </span>{" "}
                      above to generate telemetry.
                    </td>
                  </tr>
                )}
                {report?.tasks.map((task) => {
                  const isSelected = task.task_id === selectedTaskId;
                  return (
                    <tr
                      key={task.task_id}
                      onClick={() => setSelectedTaskId(task.task_id)}
                      className={`cursor-pointer transition ${
                        isSelected
                          ? "bg-cyan-500/10"
                          : "hover:bg-slate-800/50"
                      }`}
                    >
                      <td className="px-4 py-3.5">
                        <div className="font-mono text-[11px] text-cyan-300">
                          {task.task_id}
                        </div>
                        <div className="mt-0.5 font-medium text-slate-100">
                          {task.title}
                        </div>
                      </td>
                      <td className="px-3 py-3.5">
                        <span
                          className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${
                            DIFFICULTY_STYLES[task.difficulty] ??
                            "border-slate-700 bg-slate-800 text-slate-300"
                          }`}
                        >
                          {task.difficulty}
                        </span>
                      </td>
                      <td className="px-3 py-3.5">
                        <span
                          className={`inline-flex rounded-full px-2.5 py-0.5 font-mono text-[10px] font-semibold ${
                            task.passed
                              ? "border border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                              : "border border-rose-500/40 bg-rose-500/15 text-rose-300"
                          }`}
                        >
                          {task.passed ? "PASS" : "FAIL"}
                        </span>
                      </td>
                      <td className="px-3 py-3.5 text-right font-mono font-semibold text-slate-200">
                        {task.reward}
                      </td>
                      <td className="px-3 py-3.5 text-right font-mono text-slate-400">
                        {task.reset_ms.toFixed(2)} ms
                      </td>
                      <td className="px-3 py-3.5 text-right font-mono text-slate-300">
                        {task.task_latency_ms.toFixed(2)} ms
                      </td>
                      <td className="px-4 py-3.5 text-right font-mono text-slate-300">
                        {task.tool_calls}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Interactive Trajectory & Verifier Diff Inspector */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 lg:col-span-5">
          {!selectedTask ? (
            <div className="flex h-full min-h-[320px] items-center justify-center text-sm text-slate-400">
              Select a benchmark task to inspect its trajectory and verifier assertions.
            </div>
          ) : (
            <div className="space-y-6">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs text-cyan-300">
                    {selectedTask.task_id}
                  </span>
                  <span
                    className={`rounded-full px-2.5 py-0.5 font-mono text-[10px] font-semibold ${
                      selectedTask.passed
                        ? "border border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                        : "border border-rose-500/40 bg-rose-500/15 text-rose-300"
                    }`}
                  >
                    REWARD = {selectedTask.reward}
                  </span>
                </div>
                <h3 className="mt-1 text-base font-semibold text-slate-100">
                  {selectedTask.title}
                </h3>
                <p className="mt-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs leading-relaxed text-slate-300">
                  {selectedTask.prompt}
                </p>
              </div>

              {/* Verifier Diff */}
              <div>
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Deterministic DB Verifier Assertions (
                  {selectedTask.verifier.checks.filter((c) => c.passed).length}/
                  {selectedTask.verifier.checks.length})
                </h4>
                <div className="space-y-1.5">
                  {selectedTask.verifier.checks.map((check) => (
                    <div
                      key={check.name}
                      className={`flex items-start justify-between gap-3 rounded-lg border px-3 py-2 text-xs ${
                        check.passed
                          ? "border-emerald-500/20 bg-emerald-500/5 text-slate-200"
                          : "border-rose-500/30 bg-rose-500/10 text-rose-100"
                      }`}
                    >
                      <div>
                        <div className="font-mono text-[11px] font-medium">
                          {check.name}
                        </div>
                        {!check.passed && (
                          <div className="mt-1 font-mono text-[10px] text-rose-200">
                            expected: {JSON.stringify(check.expected)} | actual:{" "}
                            {JSON.stringify(check.actual)}
                          </div>
                        )}
                      </div>
                      <span
                        className={`shrink-0 font-mono text-[10px] font-semibold ${
                          check.passed ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {check.passed ? "OK" : "FAIL"}
                      </span>
                    </div>
                  ))}
                </div>

                {Object.keys(selectedTask.verifier.diff).length > 0 && (
                  <div className="mt-3 rounded-lg border border-rose-500/30 bg-rose-950/30 p-3">
                    <div className="mb-1.5 font-mono text-[11px] font-semibold uppercase text-rose-300">
                      Expected vs. Actual DB Diff
                    </div>
                    <pre className="overflow-x-auto font-mono text-[11px] text-rose-100">
                      {JSON.stringify(selectedTask.verifier.diff, null, 2)}
                    </pre>
                  </div>
                )}
              </div>

              {/* Step-by-Step Tool Trajectory */}
              <div>
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Tool-Call Trajectory ({selectedTask.steps.length} steps)
                </h4>
                <div className="space-y-2">
                  {selectedTask.steps.map((step) => (
                    <div
                      key={step.step}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            #{step.step}
                          </span>
                          <span className="font-mono font-semibold text-cyan-300">
                            {step.tool_name}
                          </span>
                        </div>
                        <span className="font-mono text-[11px] text-slate-400">
                          {step.latency_ms.toFixed(2)} ms
                        </span>
                      </div>
                      <pre className="mt-2 overflow-x-auto rounded bg-slate-900/90 p-2 font-mono text-[11px] text-slate-300">
                        {JSON.stringify(step.arguments, null, 2)}
                      </pre>
                      <div className="mt-1.5 font-mono text-[11px] text-slate-400">
                        {step.response_summary}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </section>
    </main>
  );
}
