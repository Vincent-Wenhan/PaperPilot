import type { ArtifactItem, AgentEvent, WorkflowStatus } from "@/lib/workbench-types";

export const API_BASE =
  (process.env.NEXT_PUBLIC_PAPERPILOT_API_BASE || "http://127.0.0.1:8000").replace(/\/$/, "");

export type ApiRun = {
  run_id: string;
  project_id: string;
  mode: "reproduce" | "productize";
  status: WorkflowStatus;
  task: string;
  created_at: string;
  updated_at: string;
  summary: string;
  inputs: Record<string, string>;
  result_summary: Record<string, unknown>;
  plan: string[];
};

export type ApiRunCreateRequest = {
  mode: "reproduce" | "productize";
  project_id: string;
  task: string;
  pdf_path?: string;
  pdf_paths?: string[];
  github_url?: string;
  hardware?: string;
  gpu_info?: string;
  goal?: string;
  target_user?: string;
  product_goal?: string;
  preferred_type?: string;
  run_pipeline?: boolean;
  api_key?: string;
  base_url?: string;
  model?: string;
  implementation_model?: string;
  mock_mode?: boolean;
};

export type ApiLlmConfig = {
  configured?: boolean;
  api_key: string;
  base_url: string;
  model: string;
  implementation_model: string;
};

export type ApiLlmConnectionRequest = {
  api_key: string;
  base_url: string;
  model: string;
  mock_mode: boolean;
};

export type ApiProductizeProposalExecuteRequest = {
  api_key?: string;
  base_url?: string;
  model?: string;
  mock_mode?: boolean;
};

export type ApiLlmConnectionResult = {
  ok: boolean;
  message: string;
  endpoint: string;
  model: string;
  mock_mode: boolean;
};

export type ApiEvent = {
  sequence?: number;
  event_id: string;
  run_id: string;
  node: string;
  agent: string;
  event_type: string;
  status: WorkflowStatus;
  message: string;
  payload?: Record<string, unknown>;
  created_at: string;
};

export type ApiAction = {
  action_id: string;
  run_id: string;
  agent: string;
  tool: "run_command" | "apply_patch";
  command: string;
  cwd: string;
  execution_mode: "safe" | "review" | "sandbox";
  patch_id: string;
  path: string;
  risk: "low" | "medium" | "high" | "blocked";
  reason: string;
  files?: string[];
  risk_reason?: string;
  expected_effect?: string;
  status: "pending" | "approved" | "rejected" | "edited";
  edited_command: string;
  execution_status: "not_started" | "running" | "succeeded" | "failed" | "blocked";
  execution_result: Record<string, unknown>;
};

export type ApiCommandRunResult = {
  run_id: string;
  command: string;
  cwd: string;
  mode: string;
  executed: boolean;
  risk_level: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  blocked_reason: string | null;
};

export type ApiPatchApplyResult = {
  patch_id: string;
  path: string;
  applied: boolean;
  message: string;
  syntax_ok: boolean;
  syntax_failures: Array<Record<string, string>>;
};

export type ApiActionExecutionResult = {
  action: ApiAction;
  message: string;
  execution_status: ApiAction["execution_status"];
  command_result: ApiCommandRunResult | null;
  patch_result: ApiPatchApplyResult | null;
  blocked_reason: string | null;
};

export type ApiRevisionAction =
  | "revise_prd"
  | "reduce_mvp_scope"
  | "revise_prototype"
  | "accept_with_warning";

export type ApiRevisionRequest = {
  issue_id: string;
  action: ApiRevisionAction;
  instruction?: string;
};

export type ApiRevisionResult = {
  run_id: string;
  issue_id: string;
  action: ApiRevisionAction;
  status: WorkflowStatus;
  message: string;
  revision_history: Array<Record<string, unknown>>;
};

export class ApiRequestError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.detail = detail;
  }
}

export type ApiArtifact = {
  artifact_id: string;
  run_id: string;
  name: string;
  kind: string;
  path: string;
  size_bytes: number;
  status: WorkflowStatus;
};

export type ApiFileNode = {
  path: string;
  name: string;
  kind: "file" | "directory";
  size_bytes: number;
};

export type ApiFileContent = {
  path: string;
  content: string;
  truncated: boolean;
};

export type ApiWorkbenchSnapshot = {
  project_id: string;
  active_run: ApiRun;
  events: ApiEvent[];
  actions: ApiAction[];
  artifacts: ApiArtifact[];
  files: ApiFileNode[];
};

export type ApiGraphNode = {
  id: string;
  label: string;
  agent: string;
  status: WorkflowStatus;
  startedAt: string;
  finishedAt: string;
  inputArtifacts: string[];
  outputArtifacts: string[];
  toolCalls: Array<{
    eventId: string;
    type: string;
    message: string;
    payload: Record<string, unknown>;
    timestamp: string;
  }>;
  issues: Array<{
    eventId: string;
    message: string;
    payload: Record<string, unknown>;
  }>;
};

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(API_BASE + path, { cache: "no-store", ...options });
  if (!response.ok) {
    const text = await response.text();
    let detail: any;
    try {
      const body = JSON.parse(text);
      detail = body.error ?? body.detail;
    } catch {
      detail = text;
    }
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map(item => item.msg).join(", ")
      : detail?.message;
    throw new ApiRequestError(message || `Request failed (HTTP ${response.status})`, response.status, detail);
  }
  return response.json() as Promise<T>;
}

function post<T>(path: string, body?: unknown) {
  return request<T>(path, {
    method: "POST",
    ...(body === undefined ? {} : {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  });
}

export function uploadPdf(file: File) {
  const body = new FormData();
  body.append("file", file);
  return request<{ file_id: string; pdf_path: string }>("/api/upload/pdf", { method: "POST", body });
}

export const fetchLlmConfig = () => request<ApiLlmConfig>("/api/llm/config");
export const saveLlmConfig = (config: ApiLlmConfig) => post<ApiLlmConfig>("/api/llm/config", config);
export const testLlmConnection = (config: ApiLlmConnectionRequest) => post<ApiLlmConnectionResult>("/api/llm/test", config);
export const fetchWorkbenchSnapshot = () => request<ApiWorkbenchSnapshot>("/api/workbench/mock");
export const createRun = (input: ApiRunCreateRequest) => post<ApiRun>("/api/runs", input);
export const fetchRun = (id: string) => request<ApiRun>(`/api/runs/${id}`);
export const fetchRunEvents = (id: string) => request<ApiEvent[]>(`/api/runs/${id}/events`);
export const fetchRunGraph = (id: string) => request<ApiGraphNode[]>(`/api/runs/${id}/graph`);
export const fetchRunActions = (id: string) => request<ApiAction[]>(`/api/runs/${id}/actions`);
export const fetchCommandResults = (id: string) => request<ApiCommandRunResult[]>(`/api/commands/${id}/result`);
export const fetchPatches = (id: string) => request<ApiPatch[]>(`/api/patches/${id}`);
export const fetchArtifacts = (id: string, offset = 0) => request<ApiArtifact[]>(`/api/artifacts/${id}${offset ? "?offset=" + offset : ""}`);
export const fetchFiles = (id: string, offset = 0) => request<ApiFileNode[]>(`/api/files/${id}${offset ? "?offset=" + offset : ""}`);
export const fetchFileContent = (id: string, path: string) =>
  request<ApiFileContent>(`/api/files/${id}/content?${new URLSearchParams({ path })}`);
export const approveAction = (id: string) => post<ApiAction>(`/api/actions/${id}/approve`);
export const executeAction = (id: string) => post<ApiActionExecutionResult>(`/api/actions/${id}/execute`);
export const rejectAction = (id: string) => post<ApiAction>(`/api/actions/${id}/reject`);
export const editAction = (id: string, command: string) => post<ApiAction>(`/api/actions/${id}/edit`,
  { edited_command: command, reason: "Edited in the workbench" });
export const requestRevision = (id: string, revision: ApiRevisionRequest) =>
  post<ApiRevisionResult>(`/api/runs/${id}/revision`, revision);

export function eventFromApi(event: ApiEvent): AgentEvent {
  return {
    id: event.event_id,
    runId: event.run_id,
    node: event.node,
    time: new Date(event.created_at).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }),
    createdAt: event.created_at,
    agent: event.agent,
    eventType: event.event_type,
    message: event.message,
    payload: event.payload ?? {},
    status: event.status,
  };
}

export function artifactFromApi(artifact: ApiArtifact): ArtifactItem {
  return {
    id: artifact.artifact_id,
    name: artifact.name,
    kind: artifact.kind,
    path: artifact.path,
    status: artifact.status,
  };
}

export type ApiPatch = {
  patch_id: string;
  run_id: string;
  path: string;
  old_content: string;
  new_content: string;
  unified_diff: string;
  reason: string;
  status: "proposed" | "applied" | "rejected";
};

export type ApiRunResult = {
  pipeline_status?: string;
  productize_stage?: string;
  productize_proposals?: ApiProductProposal[];
  selected_proposal?: ApiProductProposal;
  errors?: string[];
  llm_attempts?: number;
  llm_failures?: number;
  report_ready?: boolean;
  run_script_ready?: boolean;
  generated_files?: number;
  product_output_dir?: string;
  detected_problems?: string[];
  revision_suggestions?: string[];
  safety_warnings?: string[];
  [key: string]: unknown;
};

export type ApiProductProposal = {
  product_name?: string;
  target_user?: string;
  product_goal?: string;
  jtbd?: string;
  prd?: {
    product_name?: string;
    problem_statement?: string;
    core_features?: string[];
    user_flow?: string[];
    risks?: string[];
  };
  mvp_scope?: {
    must_have?: string[];
    should_have?: string[];
    could_have?: string[];
    wont_have?: string[];
  };
  risks?: string[];
};

export const fetchRunResult = (id: string) => request<ApiRunResult>(`/api/runs/${id}/result`);
export const executeProductizeProposal = (id: string, index: number, config: ApiProductizeProposalExecuteRequest = {}) =>
  post<ApiRunResult>(`/api/runs/${id}/productize/proposals/${index}/execute`, config);

export const fetchRecentRuns = () => request<ApiRun[]>("/api/runs");

export type RunSnapshot = {
  run: ApiRun;
  graph: ApiGraphNode[];
  actions: ApiAction[];
  commands: ApiCommandRunResult[];
  result: ApiRunResult | null;
};

export const fetchLiveState = (id: string) => request<RunSnapshot>("/api/runs/" + id + "/state");
