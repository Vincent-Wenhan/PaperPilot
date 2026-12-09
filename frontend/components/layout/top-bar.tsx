"use client";

import { useState } from "react";
import { fetchRecentRuns, type ApiRun } from "@/lib/api";
import { ChevronRight, History, Play } from "lucide-react";
import { StatusPill } from "@/components/status-pill";
import type { WorkflowStatus } from "@/lib/workbench-types";

export type TopBarRunState = {
  projectName: string;
  runId?: string;
  mode: "reproduce" | "productize";
  status: WorkflowStatus;
  elapsed?: string;
  model?: string;
};

type TopBarProps = {
  run: TopBarRunState;
  onNewRun: () => void;
  onSelectRun?: (id: string) => void;
  onModeChange?: (mode: "reproduce" | "productize") => void;
};

export function TopBar({ run, onNewRun, onModeChange, onSelectRun }: TopBarProps) {
  const [runs, setRuns] = useState<ApiRun[]>([]);
  const [status, setStatus] = useState("");
  async function loadHistory() {
    setStatus("Loading runs…");
    try {
      const items = await fetchRecentRuns();
      setRuns(items);
      setStatus(items.length ? "" : "No saved runs yet.");
    } catch {
      setStatus("Could not load run history.");
    }
  }
  return (
    <header className="topbar" aria-label="Project context">
      <div className="breadcrumbs">
        <span>Projects</span>
        <ChevronRight size={15} />
        <strong>{run.projectName}</strong>
      </div>

      <label className="mode-control">
        <span>Mode:</span>
        <select
          className="mode-select"
          aria-label="Workbench mode"
          value={run.mode}
          onChange={(event) => onModeChange?.(event.target.value as "reproduce" | "productize")}
        >
          <option value="reproduce">Reproduce</option>
          <option value="productize">Product Design</option>
        </select>
      </label>

      <div className="topbar-spacer" />

      <div className="run-status">
        <span className="live-dot" />
        <strong>{run.runId ?? "No Run"}</strong>
        <StatusPill status={run.status} />
        <span>{run.elapsed ?? "00:00:00"}</span>
      </div>

      <div className="new-run-group">
        <button className="command-button primary" type="button" onClick={onNewRun}>
          <Play size={16} fill="currentColor" />
          <span>New Run</span>
        </button>
      </div>

      <details className="run-history" onToggle={(event) => { if (event.currentTarget.open) void loadHistory(); }}>
        <summary aria-label="Run history" title="Run history"><History size={17} /></summary>
        <div className="history-list">
          <strong>Recent runs</strong>
          {status && <p role="status">{status}</p>}
          {!status && runs.map((item) => (
            <button key={item.run_id} type="button" onClick={(event) => {
              event.currentTarget.closest("details")?.removeAttribute("open");
              onSelectRun?.(item.run_id);
            }}>
              <span>{item.task || item.run_id}</span>
              <small>{item.mode} · {item.status.replace("_", " ")}</small>
            </button>
          ))}
        </div>
      </details>
    </header>
  );
}
