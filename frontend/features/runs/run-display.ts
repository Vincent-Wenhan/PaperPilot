import { ApiRequestError, type ApiRun, type ApiAction, type ApiCommandRunResult, type ApiRunResult } from "@/lib/api";
import type { ProjectNavItem } from "@/lib/workbench-types";
import type { RunFormState } from "@/components/layout/project-sidebar";

export function computeElapsed(createdAt?: string, endedAt?: string): string {
  if (!createdAt) return "00:00:00";
  const start = new Date(createdAt).getTime();
  const diff = Math.max(0, (endedAt ? Date.parse(endedAt) : Date.now()) - start);
  const h = Math.floor(diff / 3600000);
  const m = Math.floor((diff % 3600000) / 60000);
  const s = Math.floor((diff % 60000) / 1000);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function buildNavItems({
  run,
  form,
  paperInput,
  repoInput,
  productGoal,
  targetUser,
}: {
  run: ApiRun | null;
  form: RunFormState;
  paperInput: string;
  repoInput: string;
  productGoal: string;
  targetUser: string;
}): ProjectNavItem[] {
  const hasPaper = Boolean(paperInput.trim());
  const hasRepo = Boolean(repoInput.trim());
  const productMeta = [targetUser, productGoal].filter(Boolean).join(" / ");
  return [
    {
      id: "paper",
      label: hasPaper ? compactLabel(paperInput) : "No paper selected",
      meta: hasPaper ? "paper input ready" : "upload a PDF",
      status: hasPaper ? "success" : "pending",
    },
    {
      id: "repo",
      label: hasRepo ? compactLabel(repoInput) : "No repository selected",
      meta: hasRepo ? "repository input ready" : "add a GitHub URL",
      status: hasRepo ? "success" : "pending",
    },
    {
      id: "run",
      label: run?.run_id ?? "No backend run yet",
      meta: run ? `${run.mode} workflow` : `${form.mode} draft`,
      status: run?.status ?? "pending",
    },
    {
      id: "product",
      label: productGoal ? compactLabel(productGoal) : "Product goal",
      meta: productMeta || "optional for productize mode",
      status: productGoal ? "revised" : "pending",
    },
  ];
}

function compactLabel(value: string) {
  const trimmed = value.trim();
  if (trimmed.length <= 36) {
    return trimmed;
  }
  return `${trimmed.slice(0, 33)}...`;
}

export function appendUniquePaths(existing: string[], additions: string[]): string[] {
  return Array.from(new Set([...existing, ...additions].filter(Boolean)));
}

export function describeActionError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (typeof error.detail === "object" && error.detail !== null) {
      const detail = error.detail as Record<string, unknown>;
      if (typeof detail.message === "string") {
        return detail.message;
      }
      if (typeof detail.blocked_reason === "string") {
        return detail.blocked_reason;
      }
    }
    return error.message || `API returned ${error.status}`;
  }
  return error instanceof Error ? error.message : "action failed";
}

export function formatCommandResults(results: ApiCommandRunResult[]): string {
  if (!results.length) {
    return "";
  }
  return results
    .map((result, index) => {
      const lines = [
        `$ ${result.command}`,
        `cwd: ${result.cwd}`,
        `mode: ${result.mode}`,
        `risk: ${result.risk_level}`,
        `executed: ${String(result.executed)}`,
        `exit_code: ${result.exit_code ?? "not available"}`,
      ];
      if (result.blocked_reason) {
        lines.push(`blocked_reason: ${result.blocked_reason}`);
      }
      if (result.stdout) {
        lines.push("", "stdout:", result.stdout.trimEnd());
      }
      if (result.stderr) {
        lines.push("", "stderr:", result.stderr.trimEnd());
      }
      return [`# Command result ${index + 1}`, ...lines].join("\n");
    })
    .join("\n\n");
}

export function buildResultSummary(
  runResult: ApiRunResult | null,
  actions: ApiAction[],
  commands: ApiCommandRunResult[],
): Record<string, unknown> | null {
  if (!runResult && !actions.length && !commands.length) {
    return null;
  }
  return {
    run: runResult,
    actions: actions.map((action) => ({
      action_id: action.action_id,
      tool: action.tool,
      status: action.status,
      execution_status: action.execution_status,
      command: action.edited_command || action.command || undefined,
      cwd: action.cwd || undefined,
      patch_id: action.patch_id || undefined,
      path: action.path || undefined,
      result: Object.keys(action.execution_result ?? {}).length
        ? action.execution_result
        : undefined,
    })),
    commands,
  };
}
