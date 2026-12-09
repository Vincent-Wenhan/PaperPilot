"use client";

import type { ChangeEvent, FormEvent } from "react";
import { useEffect, useRef, useState } from "react";

import { InspectorPanel } from "@/components/inspector-panel";
import { TopBar, type TopBarRunState } from "@/components/layout/top-bar";
import { ProjectSidebar } from "@/components/layout/project-sidebar";
import type { RunFormState } from "@/components/layout/project-sidebar";
import {
  CenterWorkspace,
  type WorkspaceSectionContext,
} from "@/components/layout/center-workspace";
import { BottomDock } from "@/components/layout/bottom-dock";
import {
  ActionApprovalDrawer,
  type PendingAction,
} from "@/components/approval/action-approval-drawer";
import { RunIntakeDrawer } from "@/components/run/run-intake-drawer";
import type { WorkbenchTabId } from "@/components/workbench/workbench-tabs";
import {
  issuesFromRunResult,
  type EvaluationIssue,
} from "@/components/productize/evaluation-issues";
import {
  ApiRequestError,
  createRun,
  editAction,
  eventFromApi,
  executeAction,
  executeProductizeProposal,
  fetchCommandResults,
  fetchLlmConfig,
  fetchRun,
  fetchRunActions,
  fetchRunEvents,
  fetchRunGraph,
  fetchRunResult,
  rejectAction,
  requestRevision,
  saveLlmConfig,
  testLlmConnection,
  uploadPdf,
  type ApiAction,
  type ApiCommandRunResult,
  type ApiGraphNode,
  type ApiRevisionAction,
  type ApiRun,
  type ApiRunResult,
} from "@/lib/api";
import { computeElapsed, buildNavItems, appendUniquePaths, describeActionError, formatCommandResults, buildResultSummary } from "@/features/runs/run-display";
import { enrichGraphFromEvents } from "@/lib/run-graph";
import { useRunStream } from "@/features/runs/use-run-stream";
import type {
  AgentEvent,
  RunMode,
  WorkflowStatus,
} from "@/lib/workbench-types";

const defaultRunForm: RunFormState = {
  project_id: "paperpilot_workspace",
  mode: "reproduce",
  task: "",
  pdf_path: "",
  pdf_paths: [],
  github_url: "",
  hardware: "CPU only",
  gpu_info: "",
  goal: "minimal training experiment",
  target_user: "",
  product_goal: "",
  preferred_type: "auto",
  api_key: "",
  base_url: "https://api.openai.com/v1",
  model: "gpt-4o-mini",
  implementation_model: "",
  mock_mode: false,
};

const ACTIVE_RUN_STORAGE_KEY = "paperpilot.activeRunId";

function readActiveRunId(): string {
  window.localStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
  return window.sessionStorage.getItem(ACTIVE_RUN_STORAGE_KEY) ?? "";
}

function writeActiveRunId(runId: string) {
  window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, runId);
  window.localStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
}

function clearActiveRunId() {
  window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
  window.localStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
}

function isNotFoundError(error: unknown): boolean {
  return error instanceof ApiRequestError && error.status === 404;
}

export function WorkspaceShell() {
  const [apiRun, setApiRun] = useState<ApiRun | null>(null);
  const [timelineEvents, setTimelineEvents] = useState<AgentEvent[]>([]);
  const [graphNodes, setGraphNodes] = useState<ApiGraphNode[]>([]);
  const editedForm = useRef(false);
  const [runForm, setRunForm] = useState<RunFormState>(defaultRunForm);
  const [creatingRun, setCreatingRun] = useState(false);
  const [testingConnection, setTestingConnection] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [query, setQuery] = useState("");
  const [selectedNavId, setSelectedNavId] = useState("run");
  const [apiActions, setApiActions] = useState<ApiAction[]>([]);
  const [notice, setNotice] = useState(
    "Upload a PDF and configure agent settings, then create a backend run.",
  );
  const [uploadedFileName, setUploadedFileName] = useState("");
  const [uploadingPdf, setUploadingPdf] = useState(false);

  const [newRunDrawerOpen, setNewRunDrawerOpen] = useState(false);
  const [approvalOpen, setApprovalOpen] = useState(true);
  const [activeWorkbenchTab, setActiveWorkbenchTab] = useState<WorkbenchTabId>("workflow");
  const [runResult, setRunResult] = useState<ApiRunResult | null>(null);
  const [evaluationIssues, setEvaluationIssues] = useState<EvaluationIssue[]>([]);
  const [commandResults, setCommandResults] = useState<ApiCommandRunResult[]>([]);
  const [approvalBusyId, setApprovalBusyId] = useState("");
  const [executingProductizeProposalIndex, setExecutingProductizeProposalIndex] = useState<number | null>(null);

  const activeRunId = apiRun?.run_id;
  const selectedRun = useRef<string | undefined>(undefined);
  const selection = useRef(0);
  const currentProject = apiRun?.project_id ?? runForm.project_id;
  const currentMode = apiRun?.mode ?? runForm.mode;
  const currentTask =
    apiRun?.task || runForm.task || "New PaperPilot research run";
  const paperInput =
    apiRun?.inputs?.pdf_paths ||
    apiRun?.inputs?.pdf_path ||
    runForm.pdf_paths.join("\n") ||
    runForm.pdf_path;
  const repoInput = apiRun?.inputs?.github_url ?? runForm.github_url;
  const productGoal = apiRun?.inputs?.product_goal ?? runForm.product_goal;
  const targetUser = apiRun?.inputs?.target_user ?? runForm.target_user;
  const currentModel = apiRun?.inputs?.llm_model ?? runForm.model;
  const topBarRun: TopBarRunState = {
    projectName: currentProject,
    runId: apiRun?.run_id,
    mode: currentMode,
    status: apiRun?.status ?? "pending",
    elapsed: computeElapsed(apiRun?.created_at, apiRun?.status === "running" ? undefined : apiRun?.updated_at),
    model: currentModel,
  };

  const projectNavItems = buildNavItems({
    run: apiRun,
    form: runForm,
    paperInput,
    repoInput,
    productGoal,
    targetUser,
  });
  const visibleNavItems = projectNavItems.filter((item) => {
    const haystack = `${item.label} ${item.meta}`.toLowerCase();
    return haystack.includes(query.toLowerCase());
  });
  const pendingApprovalActions: PendingAction[] = apiActions
    .filter((action) => action.status === "pending" || action.status === "edited")
    .map((action) => ({
      id: action.action_id,
      runId: action.run_id,
      agent: action.agent,
      type: action.tool === "apply_patch" ? "apply_patch" : "run_command",
      risk:
        action.risk === "blocked"
          ? "blocked"
          : action.execution_mode === "sandbox"
            ? "sandbox"
            : action.risk === "low"
              ? "safe"
              : "review",
      reason: action.reason,
      payload: {
        command: action.edited_command || action.command,
        cwd: action.cwd,
        path: action.path,
        patchId: action.patch_id,
        files: action.files,
        riskReason: action.risk_reason,
        expectedEffect: action.expected_effect,
      },
      status: action.status,
      executionStatus: action.execution_status,
    }));
  const displayedApprovalActions: PendingAction[] = pendingApprovalActions;
  const sectionContext: WorkspaceSectionContext = {
    projectId: currentProject,
    task: currentTask,
    paperInput,
    repoInput,
    mode: currentMode,
    model: currentModel,
    baseUrl: apiRun?.inputs?.llm_base_url ?? runForm.base_url,
    goal: apiRun?.inputs?.goal ?? runForm.goal,
    hardware: apiRun?.inputs?.hardware ?? runForm.hardware,
    gpuInfo: apiRun?.inputs?.gpu_info ?? runForm.gpu_info,
    mockMode: (apiRun?.inputs?.mock_mode ?? String(runForm.mock_mode)).toLowerCase() === "true",
    runId: apiRun?.run_id,
    runStatus: apiRun?.status ?? "pending",
    pendingActions: pendingApprovalActions.length,
    eventCount: timelineEvents.length,
    generatedFiles: Number(runResult?.generated_files ?? 0),
    pipelineStatus: String(runResult?.pipeline_status ?? apiRun?.result_summary?.pipeline_status ?? ""),
    productGoal,
    targetUser,
  };

  function clearStaleRun(runId: string, message: string) {
    clearActiveRunId();
    selectedRun.current = undefined;
    setApiRun(null);
    setApiActions([]);
    setCommandResults([]);
    setRunResult(null);
    setEvaluationIssues([]);
    setNotice(message);
    setTimelineEvents((events) => [
      {
        id: `stale-${Date.now()}`,
        time: new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
        agent: "Workbench",
        eventType: "run_stale",
        message,
        status: "failed",
      },
      ...events,
    ]);
    setGraphNodes((nodes) =>
      nodes.map((node) =>
        node.status === "running"
          ? {
              ...node,
              status: "failed",
              issues: [
                ...node.issues,
                {
                  eventId: `stale-${runId}`,
                  message,
                  payload: { runId },
                },
              ],
            }
          : node,
      ),
    );
  }

  // Load persisted LLM config on mount
  useEffect(() => {
    fetchLlmConfig()
      .then((config) => {
        if (editedForm.current) return;
        setRunForm((current) => ({
          ...current,
          mock_mode: config.configured === false || current.mock_mode,
          base_url: config.base_url || current.base_url,
          model: config.model || current.model,
          implementation_model: config.implementation_model || current.implementation_model,
        }));
      })
      .catch(() => {
        // Backend not available yet — keep defaults
      });
  }, []);

  useEffect(() => {
    if (pendingApprovalActions.length > 0) {
      setApprovalOpen(true);
    }
  }, [pendingApprovalActions.length]);

  // Reopen the selected run within the same browser tab, including pending reviews.
  useEffect(() => {
    const storedRunId = readActiveRunId();
    if (!storedRunId) {
      return;
    }
    const version = selection.current;
    const restoreRunId = storedRunId;
    let cancelled = false;
    async function restoreRun() {
      try {
        const [
          restoredRun,
          restoredEvents,
          restoredGraph,
          restoredActions,
          restoredCommands,
          restoredResult,
        ] = await Promise.all([
          fetchRun(restoreRunId),
          fetchRunEvents(restoreRunId),
          fetchRunGraph(restoreRunId).catch(() => []),
          fetchRunActions(restoreRunId).catch(() => []),
          fetchCommandResults(restoreRunId).catch(() => []),
          fetchRunResult(restoreRunId).catch(() => null),
        ]);
        if (cancelled || selection.current !== version) {
          return;
        }
        selectedRun.current = restoredRun.run_id;
        setApiRun(restoredRun);
        setTimelineEvents(restoredEvents.map(eventFromApi));
        setGraphNodes(enrichGraphFromEvents(restoredGraph, restoredEvents, restoredRun.mode));
        setNotice(restoredRun.summary);
        setApiActions(restoredActions);
        setCommandResults(restoredCommands);
        setRunResult(restoredResult);
        setEvaluationIssues(restoredResult ? issuesFromRunResult(restoredResult) : []);
      } catch (error) {
        if (cancelled || selection.current !== version) {
          return;
        }
        if (isNotFoundError(error)) {
          clearStaleRun(
            restoreRunId,
            `Run ${restoreRunId} is no longer available in the backend process. The backend may have restarted; start a new run or inspect saved outputs on disk.`,
          );
          return;
        }
        const message = error instanceof Error ? error.message : "restore failed";
        setNotice(`Could not restore previous run: ${message}`);
      }
    }
    void restoreRun();
    return () => {
      cancelled = true;
    };
  }, []);

  useRunStream(activeRunId, event => {
    setTimelineEvents(events => events.some(item => item.id === event.event_id)
      ? events : [eventFromApi(event), ...events]);
  }, ({ run, graph, actions, commands, result }) => {
    if (selectedRun.current !== run.run_id) return;
    setApiRun(run);
    setGraphNodes(graph);
    setApiActions(actions);
    setCommandResults(commands);
    setRunResult(result);
    setEvaluationIssues(result ? issuesFromRunResult(result) : []);
  }, id => clearStaleRun(id, "This run is no longer available."));

  function addTimelineEvent(message: string, status: WorkflowStatus = "running") {
    setTimelineEvents((events) => [
      {
        id: `local-${Date.now()}`,
        time: new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
        agent: "Workbench",
        eventType: "ui_action",
        message,
        status,
      },
      ...events,
    ]);
  }

  function updateRunForm<K extends keyof RunFormState>(
    key: K,
    value: RunFormState[K],
  ) {
    editedForm.current = true;
    setRunForm((current) => ({ ...current, [key]: value }));
  }

  function handleModeChange(mode: "reproduce" | "productize") {
    updateRunForm("mode", mode);
    if (apiRun) openNewRun();
  }

  function openNewRun() {
    if (apiRun) {
      setUploadedFileName("");
      setRunForm(current => ({ ...current, pdf_path: "", pdf_paths: [] }));
    }
    setNotice("Choose a paper and configure the run.");
    setNewRunDrawerOpen(true);
  }

  function handleSidebarNavSelect(id: string) {
    setSelectedNavId(id);
    if (id === "project" || id === "run") {
      setActiveWorkbenchTab("workflow");
      setNotice(
        id === "run"
          ? apiRun
            ? `Showing workflow for ${apiRun.run_id}.`
            : "No backend run yet. Use New Run to submit a paper and repository."
          : `Showing project overview for ${currentProject}.`,
      );
      return;
    }
    if (id === "agents") {
      setActiveWorkbenchTab("product");
      setNotice(
        currentMode === "productize"
          ? "Showing product-design agent outputs for the active run."
          : "Agent outputs appear in the workflow and inspector after a run starts.",
      );
      return;
    }
    if (id === "paper") {
      setNotice("Showing paper input for the active workspace.");
      return;
    }
    if (id === "repo") {
      setNotice("Showing repository input for the active workspace.");
      return;
    }
    if (id === "settings") {
      setNotice("Showing local runtime settings.");
    }
  }

  function showWorkflow() {
    setSelectedNavId("run");
    setActiveWorkbenchTab("workflow");
  }

  async function handleFileUpload(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!files.length) return;
    const invalidFile = files.find((file) => !file.name.toLowerCase().endsWith(".pdf"));
    if (invalidFile) {
      setNotice("Only PDF files are supported.");
      return;
    }
    if (files.some((file) => file.size > 100 * 1024 * 1024)) {
      setNotice("Each PDF must be 100 MB or smaller.");
      return;
    }
    setUploadingPdf(true);
    const multiProductize = runForm.mode === "productize" && files.length > 1;
    setNotice(
      multiProductize
        ? `Uploading ${files.length} PDFs...`
        : `Uploading ${files[0].name}...`,
    );
    try {
      const uploaded = await Promise.all(files.map((file) => uploadPdf(file)));
      const pdfPaths = uploaded.map((item) => item.pdf_path).filter(Boolean);
      const displayedPdfPaths =
        runForm.mode === "productize"
          ? appendUniquePaths(runForm.pdf_paths, pdfPaths)
          : pdfPaths;
      setRunForm((current) => {
        if (current.mode !== "productize") {
          return {
            ...current,
            pdf_path: pdfPaths[0] ?? "",
            pdf_paths: [],
          };
        }
        const nextPdfPaths = appendUniquePaths(current.pdf_paths, pdfPaths);
        return {
          ...current,
          pdf_path: nextPdfPaths[0] ?? "",
          pdf_paths: nextPdfPaths,
        };
      });
      setUploadedFileName(
        runForm.mode === "productize" && displayedPdfPaths.length > 1
          ? `${displayedPdfPaths.length} PDFs selected`
          : files[0].name,
      );
      setNotice(
        files.length > 1
          ? `Uploaded ${files.length} PDFs.`
          : `Uploaded: ${files[0].name}`,
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : "Upload failed";
      setNotice(`PDF upload failed: ${message}`);
    } finally {
      setUploadingPdf(false);
    }
  }

  async function handleSaveConfig() {
    setSavingConfig(true);
    setNotice("Saving LLM configuration...");
    try {
      await saveLlmConfig({
        api_key: "",
        base_url: runForm.base_url,
        model: runForm.model,
        implementation_model: runForm.implementation_model,
      });
      setNotice("LLM configuration saved.");
      addTimelineEvent("LLM configuration saved.", "success");
    } catch (error) {
      const message = error instanceof Error ? error.message : "Save failed";
      setNotice(`Could not save LLM config: ${message}`);
    } finally {
      setSavingConfig(false);
    }
  }

  async function submitRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    const hasProductizePapers =
      runForm.mode === "productize" && runForm.pdf_paths.length > 0;
    if (!runForm.pdf_path.trim() && !hasProductizePapers) {
      setNotice("Upload a PDF file first. The backend agent pipeline needs a readable PDF.");
      return;
    }
    ++selection.current;
    setCreatingRun(true);
    setNotice("Starting PaperPilot agents through FastAPI...");
    try {
      const run = await createRun({
        ...runForm,
        project_id: runForm.project_id.trim() || "paperpilot_workspace",
        task:
          runForm.task.trim() ||
          (runForm.mode === "reproduce"
            ? "Reproduce the submitted paper and repository."
            : "Productize the submitted research into a mock-first MVP."),
        run_pipeline: true,
      });
      const [runEvents, runGraph, runActions, runCommands, initialResult] = await Promise.all([
        fetchRunEvents(run.run_id).catch(() => []),
        fetchRunGraph(run.run_id).catch(() => []),
        fetchRunActions(run.run_id).catch(() => []),
        fetchCommandResults(run.run_id).catch(() => []),
        fetchRunResult(run.run_id).catch(() => null),
      ]);
      selectedRun.current = run.run_id;
      setApiRun(run);
      writeActiveRunId(run.run_id);
      setGraphNodes(enrichGraphFromEvents(runGraph, runEvents, run.mode));
      setTimelineEvents(runEvents.map(eventFromApi));
      setApiActions(runActions ?? []);
      setCommandResults(runCommands);
      setSelectedNavId("run");
      setNotice(`Started backend run ${run.run_id}. Agent progress will update here.`);
      setNewRunDrawerOpen(false);
      setRunResult(initialResult);
      setEvaluationIssues(initialResult ? issuesFromRunResult(initialResult) : []);
      if (initialResult?.productize_stage === "proposal_review" || initialResult?.pipeline_status === "proposal_review") {
        setActiveWorkbenchTab("product");
      } else {
        setActiveWorkbenchTab("workflow");
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "Unknown API error";
      setNotice(`Could not create backend run: ${message}`);
      addTimelineEvent(`Run creation failed: ${message}`, "failed");
    } finally {
      setCreatingRun(false);
    }
  }

  async function testConnection() {
    setTestingConnection(true);
    setNotice("Testing LLM connection through FastAPI...");
    try {
      const result = await testLlmConnection({
        api_key: runForm.api_key,
        base_url: runForm.base_url,
        model: runForm.model,
        mock_mode: runForm.mock_mode,
      });
      setNotice(
        result.ok
          ? `LLM connection ok: ${result.message}`
          : `LLM connection failed: ${result.message}`,
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : "Unknown API error";
      setNotice(`Could not test LLM connection: ${message}`);
    } finally {
      setTestingConnection(false);
    }
  }

  function continueRun() {
    if (!apiRun) {
      setNotice("Create a backend run before refreshing agent state.");
      return;
    }
    void refreshCurrentRun(apiRun.run_id);
  }

  async function handleApproveAction(actionId: string) {
    const target = apiActions.find((a) => a.action_id === actionId);
    if (!target) {
      setNotice("Action is no longer available.");
      return;
    }
    setApprovalBusyId(actionId);
    try {
      const result = await executeAction(actionId);
      setNotice(result.message);
    } catch (error) {
      setNotice(`Action execution did not complete: ${describeActionError(error)}`);
    } finally {
      await refreshCurrentRun(target.run_id, { quiet: true });
      setApprovalBusyId("");
    }
  }

  async function handleEditAction(actionId: string, command: string) {
    const target = apiActions.find((a) => a.action_id === actionId);
    if (!target) {
      setNotice("Action is no longer available.");
      return;
    }
    setApprovalBusyId(actionId);
    try {
      await editAction(actionId, command);
      setNotice("Command edit saved. Review and approve it again before execution.");
    } catch (error) {
      setNotice(`Action edit failed: ${describeActionError(error)}`);
    } finally {
      await refreshCurrentRun(target.run_id, { quiet: true });
      setApprovalBusyId("");
    }
  }

  async function handleRejectAction(actionId: string) {
    const target = apiActions.find((a) => a.action_id === actionId);
    if (!target) {
      setNotice("Action is no longer available.");
      return;
    }
    setApprovalBusyId(actionId);
    try {
      await rejectAction(actionId);
      setNotice("Action rejected. No command or patch was executed.");
    } catch (error) {
      setNotice(`Action rejection failed: ${describeActionError(error)}`);
    } finally {
      await refreshCurrentRun(target.run_id, { quiet: true });
      setApprovalBusyId("");
    }
  }

  async function handleRequestRevision(issueId: string, action: ApiRevisionAction) {
    if (!apiRun) {
      setNotice("Create or restore a productize run before requesting a revision.");
      return;
    }
    try {
      const result = await requestRevision(apiRun.run_id, {
        issue_id: issueId,
        action,
      });
      setNotice(result.message);
      await refreshCurrentRun(apiRun.run_id, { quiet: true });
    } catch (error) {
      setNotice(`Revision request failed: ${describeActionError(error)}`);
    }
  }

  async function handleExecuteProductizeProposal(proposalIndex: number) {
    if (!apiRun) {
      setNotice("Create or restore a productize run before executing a proposal.");
      return;
    }
    setExecutingProductizeProposalIndex(proposalIndex);
    setNotice(`Executing product proposal ${proposalIndex + 1}...`);
    try {
      const result = await executeProductizeProposal(apiRun.run_id, proposalIndex, {
        api_key: runForm.api_key,
      });
      if (selectedRun.current !== apiRun.run_id) return;
      setRunResult(result);
      setEvaluationIssues(issuesFromRunResult(result));
      setActiveWorkbenchTab("product");
      addTimelineEvent(`Executed product proposal ${proposalIndex + 1}.`, "success");
      await refreshCurrentRun(apiRun.run_id, { quiet: true });
      setNotice("Selected product proposal executed.");
    } catch (error) {
      setNotice(`Proposal execution failed: ${describeActionError(error)}`);
    } finally {
      setExecutingProductizeProposalIndex(null);
    }
  }

  async function refreshCurrentRun(runId: string, options: { quiet?: boolean } = {}) {
    if (options.quiet && selectedRun.current !== runId) return;
    const version = ++selection.current;
    if (!options.quiet) {
      setNotice("Refreshing backend run state...");
    }
    try {
      const [
        nextRun,
        nextEvents,
        nextGraph,
        nextActions,
        nextCommands,
        nextResult,
      ] = await Promise.all([
        fetchRun(runId),
        fetchRunEvents(runId),
        fetchRunGraph(runId).catch(() => []),
        fetchRunActions(runId).catch(() => []),
        fetchCommandResults(runId).catch(() => []),
        fetchRunResult(runId).catch(() => null),
      ]);
      if (version !== selection.current) return;
      selectedRun.current = nextRun.run_id;
      setApiRun(nextRun);
      writeActiveRunId(nextRun.run_id);
      setTimelineEvents(nextEvents.map(eventFromApi));
      setGraphNodes(enrichGraphFromEvents(nextGraph, nextEvents, nextRun.mode));
      setApiActions(nextActions);
      setCommandResults(nextCommands);
      setRunResult(nextResult);
      setEvaluationIssues(nextResult ? issuesFromRunResult(nextResult) : []);
      if (
        nextRun.mode === "productize" &&
        (nextResult?.productize_stage === "proposal_review" ||
          nextResult?.pipeline_status === "proposal_review")
      ) {
        setActiveWorkbenchTab("product");
      }
      if (!options.quiet) {
        setNotice(nextRun.summary);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "refresh failed";
      setNotice(`Could not refresh backend run state: ${message}`);
    }
  }

  return (
    <main className="workbench-shell">
      <TopBar
        run={topBarRun}
        onNewRun={openNewRun}
        onSelectRun={(id) => { showWorkflow(); void refreshCurrentRun(id); }}
        onModeChange={handleModeChange}
      />

      <section className="workspace-grid">
        <ProjectSidebar
          currentTask={currentTask}
          query={query}
          selectedNavId={selectedNavId}
          visibleNavItems={visibleNavItems}
          onQueryChange={setQuery}
          onNavSelect={handleSidebarNavSelect}
          onNewRun={openNewRun}
        />

        <CenterWorkspace
          mode={currentMode}
          notice={notice}
          timelineEvents={timelineEvents}
          runStatus={apiRun?.status ?? "pending"}
          hasRun={Boolean(apiRun)}
          graphNodes={graphNodes}
          activeTab={activeWorkbenchTab}
          activeNavId={selectedNavId}
          sectionContext={sectionContext}
          onTabChange={setActiveWorkbenchTab}
          onContinueRun={continueRun}
          onOpenRunDrawer={() => setNewRunDrawerOpen(true)}
          onShowWorkflow={showWorkflow}
          onRequestRevision={(issueId, action) => void handleRequestRevision(issueId, action)}
          runResult={runResult}
          onExecuteProductizeProposal={(index) => void handleExecuteProductizeProposal(index)}
          executingProductizeProposalIndex={executingProductizeProposalIndex}
          evaluationIssues={evaluationIssues}
        />

        <InspectorPanel
          events={timelineEvents}
          refreshToken={apiRun?.updated_at ?? ""}
          runId={apiRun?.run_id ?? ""}
          runStatus={apiRun?.status ?? "pending"}
          preview={false}
        />
      </section>

      <BottomDock
        events={timelineEvents}
        commandResults={formatCommandResults(commandResults)}
        resultSummary={buildResultSummary(runResult, apiActions, commandResults)}
        runId={apiRun?.run_id}
      />

      <ActionApprovalDrawer
        open={approvalOpen && displayedApprovalActions.length > 0}
        actions={displayedApprovalActions}
        busyActionId={approvalBusyId}
        onClose={() => setApprovalOpen(false)}
        onApprove={(id) => void handleApproveAction(id)}
        onEdit={(id, command) => void handleEditAction(id, command)}
        onReject={(id) => void handleRejectAction(id)}
      />

      <RunIntakeDrawer
        open={newRunDrawerOpen}
        notice={notice}
        runForm={runForm}
        creatingRun={creatingRun}
        testingConnection={testingConnection}
        savingConfig={savingConfig}
        uploadingPdf={uploadingPdf}
        uploadedFileName={uploadedFileName}
        onClose={() => setNewRunDrawerOpen(false)}
        onFormUpdate={updateRunForm}
        onFileUpload={handleFileUpload}
        onSaveConfig={handleSaveConfig}
        onTestConnection={testConnection}
        onSubmitRun={submitRun}
      />
    </main>
  );
}
