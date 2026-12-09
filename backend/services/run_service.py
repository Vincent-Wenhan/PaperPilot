"""In-memory run, approval, and agent execution state for the workbench API."""

from __future__ import annotations

import json
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import RLock
from tempfile import NamedTemporaryFile
import logging
from typing import Any
from uuid import uuid4

from backend.schemas import (
    ActionEditRequest,
    ActionExecutionResult,
    ActionRequest,
    RevisionAction,
    RevisionResult,
    CommandRunResult,
    CommandRunRequest,
    PatchApplyResult,
    PatchProposeRequest,
    RunCreateRequest,
    RunRecord,
    WorkbenchEvent,
)
from backend.services.model_settings import resolve_key
from backend.services.command_service import command_service
from backend.services.event_service import STORAGE_DIR, event_service
from backend.services.patch_service import patch_service
from backend.services.workbench_mock import (
    build_mock_actions,
    build_mock_events,
    build_mock_run,
    utc_now,
)
from config import PROJECT_ROOT, WORKSPACE_DIR
from tools.command_runner import plan_command
from tools.llm_client import LLMClient
from schemas.product_schema import ProductProposal


RUN_STATE_PATH = STORAGE_DIR / "run_state.json"
MOCK_RUN_ID = "run_mock_reproduce"


REPRODUCE_PLAN = [
    "Parse paper and extract resource links",
    "Build structured research understanding",
    "Scan repository entrypoints and dependencies",
    "Generate reproduction plan and command route",
    "Review bounded command before execution",
    "Diagnose execution result and write report",
]

PRODUCTIZE_PLAN = [
    "Parse papers and normalize capability cards",
    "Build capability map and method composition",
    "Generate PRD, MVP, and MoSCoW scope",
    "Build mock-first prototype plan",
    "Evaluate product faithfulness and demo readiness",
    "Scaffold generated_product and inspect files",
]


class InMemoryRunService:
    """Small state store for local workbench development.

    The workbench keeps state in memory for now, but it calls the same
    PaperPilot pipeline functions that power the API and local workflows.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._futures: dict[str, Future] = {}
        self._proposals_in_progress: set[str] = set()
        self._runs: dict[str, RunRecord] = {}
        self._events: dict[str, list[WorkbenchEvent]] = {}
        self._actions: dict[str, list[ActionRequest]] = {}
        self._results: dict[str, dict[str, Any]] = {}
        self._llm_configs: dict[str, dict[str, Any]] = {}
        self._state_path = RUN_STATE_PATH
        self._load_state()
        self._recover_runs_from_events()
        self._recover_terminal_status_from_results()
        self._recover_stale_running_runs()
        self._normalize_productize_proposal_review_runs()
        self._normalize_resolved_review_runs()
        self.seed_mock_run()

    def _load_state(self) -> None:
        if not self._state_path.is_file():
            return
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        runs = payload.get("runs") if isinstance(payload, dict) else {}
        if isinstance(runs, dict):
            for run_id, raw_run in runs.items():
                try:
                    run = RunRecord.model_validate(raw_run)
                except Exception:
                    continue
                self._runs[str(run_id)] = run
                self._events[str(run_id)] = event_service.list_events(str(run_id))

        actions = payload.get("actions") if isinstance(payload, dict) else {}
        if isinstance(actions, dict):
            for run_id, raw_actions in actions.items():
                if not isinstance(raw_actions, list):
                    continue
                parsed_actions: list[ActionRequest] = []
                for raw_action in raw_actions:
                    try:
                        action = ActionRequest.model_validate(raw_action)
                        if action.execution_status == "running":
                            action = action.model_copy(update={"execution_status": "failed",
                                "execution_result": {"error": "Execution was interrupted by a restart."}})
                        parsed_actions.append(action)
                    except Exception:
                        continue
                self._actions[str(run_id)] = parsed_actions

        results = payload.get("results") if isinstance(payload, dict) else {}
        if isinstance(results, dict):
            for run_id, result in results.items():
                if isinstance(result, dict):
                    self._results[str(run_id)] = result

    def _recover_runs_from_events(self) -> None:
        for run_id in event_service.list_run_ids():
            if run_id == MOCK_RUN_ID:
                continue
            events = event_service.list_events(run_id)
            if not events:
                continue
            if run_id in self._runs:
                self._events[run_id] = events
                self._actions.setdefault(run_id, [])
                self._recover_terminal_status_from_events(run_id, events)
                continue
            run = self._run_record_from_events(run_id, events)
            self._runs[run_id] = run
            self._events[run_id] = events
            self._actions[run_id] = self._actions_from_events(run_id, events)
            if run.result_summary and run_id not in self._results:
                self._results[run_id] = deepcopy(run.result_summary)
        with self._lock:
            self._persist_state_locked()

    def _normalize_resolved_review_runs(self) -> None:
        for run_id in list(self._runs):
            self._finalize_run_after_review_actions(run_id)

    def _normalize_productize_proposal_review_runs(self) -> None:
        changed = False
        target_summary = "Product proposals are ready; choose one to scaffold."
        for run_id, run in list(self._runs.items()):
            if (
                run.mode != "productize"
                or run.status != "waiting_review"
                or run.result_summary.get("pipeline_status") != "proposal_review"
                or run.summary == target_summary
            ):
                continue
            self._runs[run_id] = run.model_copy(
                update={
                    "summary": target_summary,
                    "updated_at": utc_now(),
                }
            )
            changed = True
        if changed:
            with self._lock:
                self._persist_state_locked()

    def _recover_terminal_status_from_events(
        self,
        run_id: str,
        events: list[WorkbenchEvent],
    ) -> None:
        current = self._runs.get(run_id)
        if current is None or not events:
            return
        last = events[-1]
        if last.event_type not in {
            "pipeline_finished",
            "pipeline_failed",
            "proposal_executed",
            "review_actions_resolved",
        }:
            return
        if current.status not in {"running", "waiting_review"}:
            return

        recovered = self._run_record_from_events(run_id, events)
        self._runs[run_id] = recovered.model_copy(
            update={
                "project_id": current.project_id or recovered.project_id,
                "task": current.task or recovered.task,
                "inputs": current.inputs or recovered.inputs,
                "plan": current.plan or recovered.plan,
            }
        )
        if recovered.result_summary:
            self._results.setdefault(run_id, deepcopy(recovered.result_summary))

    def _recover_terminal_status_from_results(self) -> None:
        changed = False
        for run_id, result in list(self._results.items()):
            if not isinstance(result, dict):
                continue
            current = self._runs.get(run_id)
            if current is None or current.status != "running":
                continue
            pipeline_status = str(result.get("pipeline_status") or "").strip()
            if pipeline_status not in {
                "complete",
                "degraded",
                "failed",
                "hitl_paused",
                "mock",
                "proposal_review",
            }:
                continue
            result_summary = self._summarize_result(result)
            status = self._status_from_pipeline(pipeline_status)
            summary = self._summary_from_result(
                RunCreateRequest(mode=current.mode),
                result_summary,
                status,
            )
            if status == "failed" and result_summary.get("errors"):
                summary = f"{current.mode} agent pipeline failed: {result_summary['errors'][0]}"
            self._runs[run_id] = current.model_copy(
                update={
                    "status": status,
                    "summary": summary,
                    "updated_at": utc_now(),
                    "result_summary": result_summary,
                }
            )
            changed = True
        if changed:
            with self._lock:
                self._persist_state_locked()

    def _recover_stale_running_runs(self) -> None:
        changed = False
        for run_id, current in list(self._runs.items()):
            if run_id == MOCK_RUN_ID or current.status != "running":
                continue
            result_summary = {
                "pipeline_status": "failed",
                "errors": [
                    "Run was interrupted before completion. Start a new run to retry."
                ],
            }
            self._runs[run_id] = current.model_copy(
                update={
                    "status": "failed",
                    "summary": "Agent pipeline failed: run was interrupted before completion.",
                    "updated_at": utc_now(),
                    "result_summary": result_summary,
                }
            )
            self._results.setdefault(run_id, deepcopy(result_summary))
            changed = True
        if changed:
            with self._lock:
                self._persist_state_locked()

    def _run_record_from_events(
        self,
        run_id: str,
        events: list[WorkbenchEvent],
    ) -> RunRecord:
        first = events[0]
        last = events[-1]
        mode = self._mode_from_events(events)
        result_summary = (
            deepcopy(last.payload)
            if last.event_type in {"pipeline_finished", "pipeline_failed"}
            else {}
        )
        inputs = self._inputs_from_events(events)
        return RunRecord(
            run_id=run_id,
            project_id="paperpilot_workspace",
            mode=mode,
            status=last.status,
            task=self._task_from_events(events, mode),
            created_at=first.created_at,
            updated_at=last.created_at,
            summary=last.message,
            inputs=inputs,
            result_summary=result_summary,
            plan=REPRODUCE_PLAN if mode == "reproduce" else PRODUCTIZE_PLAN,
        )

    @staticmethod
    def _mode_from_events(events: list[WorkbenchEvent]) -> str:
        haystack = " ".join(
            f"{event.node} {event.message}".lower()
            for event in events
        )
        return "productize" if "productize" in haystack else "reproduce"

    @staticmethod
    def _task_from_events(events: list[WorkbenchEvent], mode: str) -> str:
        for event in events:
            if "task:" in event.message:
                return event.message.split("task:", 1)[1].strip()
        return (
            "Restored Productize run from durable event history."
            if mode == "productize"
            else "Restored Reproduce run from durable event history."
        )

    @staticmethod
    def _inputs_from_events(events: list[WorkbenchEvent]) -> dict[str, str]:
        for event in events:
            raw_inputs = event.payload.get("inputs")
            if isinstance(raw_inputs, dict):
                return {str(key): str(value) for key, value in raw_inputs.items()}
        for event in events:
            paper = event.payload.get("paper")
            repository = event.payload.get("repository")
            if paper or repository:
                return {
                    "pdf_path": str(paper or ""),
                    "github_url": str(repository or ""),
                }
        return {}

    @staticmethod
    def _actions_from_events(
        run_id: str,
        events: list[WorkbenchEvent],
    ) -> list[ActionRequest]:
        actions: dict[str, ActionRequest] = {}
        for event in events:
            if event.event_type == "human_review_required":
                try:
                    action = ActionRequest.model_validate(event.payload)
                except Exception:
                    continue
                actions[action.action_id] = action
            elif event.event_type == "action_approved":
                action_id = str(event.payload.get("action_id") or "")
                if action_id in actions:
                    actions[action_id] = actions[action_id].model_copy(
                        update={"status": "approved"}
                    )
            elif event.event_type == "action_rejected":
                action_id = str(event.payload.get("action_id") or "")
                if action_id in actions:
                    actions[action_id] = actions[action_id].model_copy(
                        update={"status": "rejected"}
                    )
            elif event.event_type in {
                "action_execution_succeeded",
                "action_execution_failed",
                "action_policy_blocked",
            }:
                action_id = str(event.payload.get("action_id") or "")
                if action_id not in actions:
                    continue
                execution_status = str(
                    event.payload.get("execution_status") or "failed"
                )
                if execution_status not in {
                    "not_started",
                    "running",
                    "succeeded",
                    "failed",
                    "blocked",
                }:
                    execution_status = "failed"
                actions[action_id] = actions[action_id].model_copy(
                    update={
                        "execution_status": execution_status,
                        "execution_result": event.payload.get("result") or {},
                    }
                )
        return [
            action.model_copy(update={"run_id": run_id})
            for action in actions.values()
        ]

    def _persist_state_locked(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "runs": {
                    run_id: run.model_dump(mode="json")
                    for run_id, run in self._runs.items()
                    if run_id != MOCK_RUN_ID
                },
                "actions": {
                    run_id: [
                        action.model_dump(mode="json")
                        for action in actions
                    ]
                    for run_id, actions in self._actions.items()
                    if run_id != MOCK_RUN_ID
                },
                "results": {
                    run_id: result
                    for run_id, result in self._results.items()
                    if run_id != MOCK_RUN_ID
                },
            }
            tmp_path = None
            try:
                with NamedTemporaryFile("w", dir=self._state_path.parent, delete=False, encoding="utf-8") as tmp:
                    tmp_path = Path(tmp.name)
                    json.dump(payload, tmp, ensure_ascii=False, default=str)
                tmp_path.replace(self._state_path)
            finally:
                if tmp_path:
                    tmp_path.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).exception("Could not persist workbench state")
            raise

    def seed_mock_run(self) -> RunRecord:
        """Register the mock workbench run so action endpoints can mutate it.

        Mock runs are tagged via the ``inputs.is_mock`` flag so the UI can
        distinguish them from real runs instead of presenting fabricated
        state as live.
        """
        run = build_mock_run()
        with self._lock:
            self._runs[run.run_id] = run
            self._events[run.run_id] = build_mock_events(run.run_id)
            self._actions[run.run_id] = build_mock_actions(run.run_id)
        return deepcopy(run)

    def create_run(
        self,
        request: RunCreateRequest,
        *,
        start_pipeline: bool = False,
    ) -> RunRecord:
        run_id = f"run_{uuid4().hex[:12]}"
        now = utc_now()
        plan = REPRODUCE_PLAN if request.mode == "reproduce" else PRODUCTIZE_PLAN
        summary = (
            (
                "Reproduce agent workflow is running."
                if request.mode == "reproduce"
                else "Productize agent workflow is running."
            )
            if start_pipeline
            else (
                "Reproduce workflow planned and waiting for runner approval."
                if request.mode == "reproduce"
                else "Productize workflow planned with mock-first scaffold review."
            )
        )
        run = RunRecord(
            run_id=run_id,
            project_id=request.project_id,
            mode=request.mode,
            status="running" if start_pipeline else "waiting_review",
            task=request.task,
            created_at=now,
            updated_at=now,
            summary=summary,
            inputs=self._inputs_from_request(request),
            plan=plan,
        )
        events = self._build_run_events(run)
        with self._lock:
            self._runs[run_id] = run
            self._events[run_id] = events
            self._actions[run_id] = []
            self._llm_configs[run_id] = self._llm_config_from_request(request)
            self._persist_state_locked()
        for event in events:
            event_service.emit(event)
        if start_pipeline:
            self._start_pipeline(run_id, request)
        return deepcopy(run)

    @staticmethod
    def _effective_mock_mode(request: RunCreateRequest) -> bool:
        return request.mock_mode

    def cancel_run(self, run_id: str, *, reason: str = "user_cancelled") -> RunRecord | None:
        """Mark a run as cancelled.  Only non-terminal runs can be cancelled."""
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            if run.status in {"success", "failed", "cancelled"}:
                raise ValueError(f"Run is already in terminal state: {run.status}")
            if run_id in self._proposals_in_progress or any(
                action.execution_status == "running" for action in self._actions.get(run_id, [])
            ):
                raise ValueError("Wait for the reviewed operation to finish.")
            future = self._futures.get(run_id)
            if future is not None:
                future.cancel()
            updated = run.model_copy(
                update={
                    "status": "cancelled",
                    "summary": f"Run cancelled: {reason}",
                    "updated_at": utc_now(),
                }
            )
            self._runs[run_id] = updated
            self._persist_state_locked()
        self._append_event(
            run_id,
            node="runner_review",
            agent="Workbench",
            event_type="run_cancelled",
            status="failed",
            message=f"Run cancelled: {reason}",
            payload={"reason": reason},
        )
        return deepcopy(updated)

    def _start_pipeline(self, run_id: str, request: RunCreateRequest) -> None:
        with self._lock:
            future = self._executor.submit(self.run_pipeline_now, run_id, request)
            self._futures[run_id] = future

        def finished(done: Future) -> None:
            with self._lock:
                if self._futures.get(run_id) is done:
                    self._futures.pop(run_id, None)
        future.add_done_callback(finished)

    def retry_run(self, run_id: str, *, from_step: str | None = None) -> RunRecord | None:
        if from_step not in {None, "", "start"}:
            raise ValueError("This workflow supports retry from the start.")
        return self._restart(run_id, retry=True)

    def resume_run(self, run_id: str, *, approved: bool = True, feedback: str = "") -> RunRecord | None:
        if not approved:
            return self.cancel_run(run_id, reason=feedback or "Resume declined")
        return self._restart(run_id, retry=False)

    def _restart(self, run_id: str, *, retry: bool) -> RunRecord | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            if retry and run.status not in {"cancelled", "failed"}:
                raise ValueError("Retry requires a failed or cancelled run.")
            if not retry and (run.status != "waiting_review" or self._results.get(run_id)):
                raise ValueError("Review the pending action or product proposal for this run.")
            if run_id in self._futures:
                raise ValueError("Wait for the previous worker to finish before restarting.")
            self._actions[run_id] = []
            self._results.pop(run_id, None)
            message = "Retrying workflow." if retry else "Starting planned workflow."
            updated = run.model_copy(update={"status": "running", "summary": message,
                                             "result_summary": {}, "updated_at": utc_now()})
            self._runs[run_id] = updated
            self._persist_state_locked()
            self._append_event(run_id, node="run_intake", agent="Workbench",
                               event_type="run_retry_started" if retry else "run_resumed",
                               status="running", message=message)
            self._start_pipeline(run_id, self._request_from_run(run))
            return deepcopy(updated)

    def _request_from_run(self, run: RunRecord) -> RunCreateRequest:
        return RunCreateRequest(
            mode=run.mode,
            project_id=run.project_id,
            task=run.task,
            pdf_path=run.inputs.get("pdf_path", ""),
            pdf_paths=run.inputs.get("pdf_paths", "").splitlines(),
            github_url=run.inputs.get("github_url", ""),
            hardware=run.inputs.get("hardware", "CPU only"),
            gpu_info=run.inputs.get("gpu_info", ""),
            goal=run.inputs.get("goal", "minimal training experiment"),
            target_user=run.inputs.get("target_user", ""),
            product_goal=run.inputs.get("product_goal", ""),
            preferred_type=run.inputs.get("preferred_type", "auto"),
            run_pipeline=True,
            api_key=self._llm_configs.get(run.run_id, {}).get("api_key", ""),
            base_url=run.inputs.get("llm_base_url", ""),
            model=run.inputs.get("llm_model", "gpt-4o-mini"),
            implementation_model=run.inputs.get("implementation_model", ""),
            mock_mode=run.inputs.get("mock_mode", "false").lower() == "true",
        )

    def _inputs_from_request(self, request: RunCreateRequest) -> dict[str, str]:
        return {
            "pdf_path": request.pdf_path,
            "pdf_paths": "\n".join(request.pdf_paths),
            "github_url": request.github_url,
            "hardware": request.hardware,
            "gpu_info": request.gpu_info,
            "goal": request.goal,
            "target_user": request.target_user,
            "product_goal": request.product_goal,
            "preferred_type": request.preferred_type,
            "llm_base_url": request.base_url,
            "llm_model": request.model,
            "implementation_model": request.implementation_model,
            "mock_mode": str(self._effective_mock_mode(request)),
        }

    @staticmethod
    def _llm_config_from_request(request: RunCreateRequest) -> dict[str, Any]:
        return {
            "api_key": request.api_key,
            "base_url": request.base_url,
            "model": request.model,
            "mock_mode": request.mock_mode,
        }

    def _build_run_events(self, run: RunRecord) -> list[WorkbenchEvent]:
        """Create input-aware run events for newly submitted workbench runs."""
        pdf_paths = [
            path.strip()
            for path in str(run.inputs.get("pdf_paths") or "").splitlines()
            if path.strip()
        ]
        if run.mode == "productize" and pdf_paths:
            paper = f"{len(pdf_paths)} papers: " + "; ".join(pdf_paths)
        else:
            paper = run.inputs.get("pdf_path") or "paper input"
        repo = run.inputs.get("github_url") or "repository input"
        task = run.task or "No task provided"
        now = utc_now()
        return [
            WorkbenchEvent(
                event_id=f"evt_{uuid4().hex[:10]}",
                run_id=run.run_id,
                node="run_intake",
                agent="Workbench",
                event_type="run_created",
                status="success",
                message=f"Created {run.mode} run for project {run.project_id}.",
                payload={"inputs": run.inputs},
                created_at=now,
            ),
            WorkbenchEvent(
                event_id=f"evt_{uuid4().hex[:10]}",
                run_id=run.run_id,
                node="input_review",
                agent="Input Router",
                event_type="input_received",
                status="running",
                message=f"Received paper: {paper}; repository: {repo}.",
                payload={"paper": paper, "repository": repo},
                created_at=now,
            ),
            WorkbenchEvent(
                event_id=f"evt_{uuid4().hex[:10]}",
                run_id=run.run_id,
                node="planner",
                agent="Planning Agent",
                event_type="plan_generated",
                status="waiting_review",
                message=f"Generated editable plan for task: {task}",
                payload={"plan": run.plan},
                created_at=now,
            ),
        ]

    def live_state(self, run_id: str) -> dict[str, Any] | None:
        from backend.services.graph_service import graph_service

        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            return {
                "run": deepcopy(run),
                "graph": graph_service.build_graph(run.mode, self._events.get(run_id, [])),
                "actions": deepcopy(self._actions.get(run_id, [])),
                "commands": command_service.list_results(run_id),
                "result": deepcopy(self._results.get(run_id)),
            }

    def recent_runs(self, limit: int) -> list[RunRecord]:
        with self._lock:
            runs = (run for run in self._runs.values() if run.run_id != MOCK_RUN_ID)
            return deepcopy(sorted(runs, key=lambda run: run.updated_at, reverse=True)[:limit])

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            run = self._runs.get(run_id)
        return deepcopy(run) if run else None

    def list_events(self, run_id: str) -> list[WorkbenchEvent]:
        with self._lock:
            return deepcopy(self._events.get(run_id, []))

    def list_actions(self, run_id: str) -> list[ActionRequest]:
        with self._lock:
            return deepcopy(self._actions.get(run_id, []))

    def create_patch_action(self, run_id: str, patch_id: str) -> ActionRequest:
        patch = patch_service.get_patch(patch_id)
        if patch is None or patch.run_id != run_id:
            raise ValueError("Patch not found")

        with self._lock:
            for action in self._actions.get(run_id, []):
                if (
                    action.tool == "apply_patch"
                    and action.patch_id == patch_id
                    and action.execution_status in {"not_started", "running"}
                    and action.status != "rejected"
                ):
                    return deepcopy(action)

            action = ActionRequest(
                action_id=f"act_{uuid4().hex[:12]}",
                run_id=run_id,
                agent="Prototype Builder Agent",
                tool="apply_patch",
                patch_id=patch.patch_id,
                path=patch.path,
                risk="medium",
                reason=patch.reason or "Apply generated patch proposal.",
            )
            self._actions.setdefault(run_id, []).append(action)
            self._persist_state_locked()
            result = deepcopy(action)

        self._append_event(
            run_id,
            node="runner_review",
            agent=result.agent,
            event_type="human_review_required",
            status="waiting_review",
            message=f"Patch {patch.patch_id} requires review before apply.",
            payload=result.model_dump(mode="json"),
        )
        return result

    def get_result(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            result = self._results.get(run_id)
        return deepcopy(result) if result is not None else None

    def request_revision(
        self,
        run_id: str,
        *,
        issue_id: str,
        action: RevisionAction,
        instruction: str = "",
    ) -> RevisionResult:
        run = self.get_run(run_id)
        if run is None:
            raise ValueError("Run not found")
        if run.mode != "productize":
            raise ValueError("Revision requests are only supported for productize runs.")

        route_by_action = {
            "revise_prd": "Product Planner Agent",
            "reduce_mvp_scope": "Product Planner Agent",
            "revise_prototype": "Prototype Builder Agent",
            "accept_with_warning": "Product Evaluator Agent",
        }
        record = {
            "revision": 0,
            "issue_id": issue_id,
            "action": action,
            "agent": route_by_action[action],
            "instruction": instruction,
            "created_at": utc_now(),
        }
        with self._lock:
            result = deepcopy(self._results.get(run_id) or {})
            history = list(result.get("revision_history") or [])
            record["revision"] = len(history) + 1
            history.append(record)
            result["revision_history"] = history
            result["last_revision_action"] = action
            self._results[run_id] = result
            self._runs[run_id] = run.model_copy(
                update={
                    "status": "revised",
                    "summary": f"Productize revision requested: {action}.",
                    "updated_at": utc_now(),
                    "result_summary": {
                        **deepcopy(run.result_summary),
                        "revision_history": history,
                        "last_revision_action": action,
                    },
                }
            )
            self._persist_state_locked()

        message = f"Queued {action} for issue {issue_id}."
        self._append_event(
            run_id,
            node="revision",
            agent=route_by_action[action],
            event_type="revision_requested",
            status="revised",
            message=message,
            payload=record,
        )
        # Actually re-run the affected agent so the user sees a real change
        # in the generated artifact, not just a history entry.
        if action in {"revise_prd", "reduce_mvp_scope", "revise_prototype"}:
            self._executor.submit(
                self._rerun_productize_agent,
                run_id,
                action,
                instruction,
            )
        return RevisionResult(
            run_id=run_id,
            issue_id=issue_id,
            action=action,
            message=message,
            revision_history=history,
        )

    def _rerun_productize_agent(
        self,
        run_id: str,
        action: RevisionAction,
        instruction: str,
    ) -> None:
        """Re-run a productize agent with the revision instruction as feedback.

        Best-effort: if the agent rerun fails, the original artifact remains
        in place so the user still has a working prototype to inspect.
        """
        try:
            from pipeline.productize_pipeline import (
                ProductizeExecutionDependencies,
                build_productize_execution_graph,
            )
            from productize import inspect_generated_product
            from productize.ui_spec import build_product_contract, build_product_ui_spec
            from schemas.product_schema import (
                ProductContract,
                ProductPlan,
                ProductProposal,
                PrototypePlan,
            )

            stored = self.get_result(run_id) or {}
            proposals = stored.get("productize_proposals") or []
            if not proposals:
                return
            proposal = ProductProposal.model_validate(proposals[0])
            papers = list(stored.get("papers") or [])
            research_synthesis = dict(stored.get("research_synthesis") or {})
            repo_path = self._repo_path_from_papers(papers)

            def _run_stage(
                stage_name: str,
                agent_factory,
                input_data: dict[str, Any],
                fallback_factory,
            ):
                try:
                    return agent_factory().run_structured(input_data)
                except Exception as exc:
                    self._append_event(
                        run_id,
                        node="revision",
                        agent=stage_name,
                        event_type="revision_failed",
                        status="failed",
                        message=f"Revision failed for {stage_name}: {exc}",
                        payload={
                            "action": action,
                            "instruction": instruction,
                            "error": str(exc),
                        },
                    )
                    return fallback_factory()

            def select_template(state: dict[str, Any]) -> str:
                from productize import select_product_template
                return select_product_template(
                    " ".join(str(p.get("paper_info", "")) for p in papers),
                    " ".join(str(p.get("method_info", "")) for p in papers),
                    " ".join(str(p.get("repo_info", "")) for p in papers),
                    _product_plan_to_markdown(
                        ProductPlan.model_validate(state["product_plan"])
                    ),
                    str(stored.get("preferred_type") or "auto"),
                )

            def build_prototype(
                product_plan: dict[str, Any],
                template_type: str,
                feedback: dict[str, Any],
            ) -> PrototypePlan:
                input_data = {
                    "product_plan": product_plan,
                    "template_type": template_type,
                }
                if feedback:
                    input_data["evaluation_feedback"] = feedback
                from agents import PrototypeBuilderAgent
                prototype = _run_stage(
                    "Prototype Builder Agent (revision)",
                    lambda: PrototypeBuilderAgent(self._client_for_run(run_id)),
                    input_data,
                    lambda: PrototypePlan.model_validate(product_plan),
                )
                return prototype

            def revise_product_plan(
                product_plan: dict[str, Any],
                evaluation: dict[str, Any],
            ) -> ProductPlan:
                input_data = {
                    "research_synthesis": research_synthesis,
                    "target_user": proposal.target_user,
                    "product_goal": proposal.product_goal,
                    "current_product_plan": product_plan,
                    "evaluation_feedback": {
                        **(evaluation or {}),
                        "revision_instruction": instruction,
                        "revision_action": action,
                    },
                }
                from agents import ProductPlannerAgent
                return _run_stage(
                    "Product Planner Agent (revision)",
                    lambda: ProductPlannerAgent(self._client_for_run(run_id)),
                    input_data,
                    lambda: ProductPlan.model_validate(product_plan),
                )

            def scaffold(state: dict[str, Any]) -> dict[str, Any]:
                from productize import scaffold_product
                plan = ProductPlan.model_validate(state["product_plan"])
                prototype = PrototypePlan.model_validate(state["prototype_plan"])
                contract = ProductContract.model_validate(
                    state.get("product_contract")
                    or build_product_contract(plan, prototype).model_dump(mode="json")
                )
                ui_spec = build_product_ui_spec(plan, prototype, product_contract=contract)
                return scaffold_product(
                    template_type=str(state["template_type"]),
                    product_spec=_product_plan_to_markdown(plan),
                    adapter_plan=_prototype_plan_to_markdown(prototype),
                    frontend_plan=_prototype_plan_to_markdown(prototype),
                    repo_path=repo_path,
                    output_dir=WORKSPACE_DIR / "runs" / run_id / "generated_product",
                    prototype_plan=prototype.model_dump(mode="json"),
                    ui_spec=ui_spec.model_dump(mode="json"),
                )

            def inspect(state: dict[str, Any]) -> dict[str, Any]:
                contract = state.get("product_contract") if isinstance(state, dict) else None
                return inspect_generated_product(
                    WORKSPACE_DIR / "runs" / run_id / "generated_product",
                    product_contract=contract,
                )

            def evaluate_product(*args, **kwargs):
                # placeholder, not used in revision path
                return None

            def revise_prototype(*args, **kwargs):
                return None

            # Build a minimal execution graph that only revises the affected artifact
            deps = ProductizeExecutionDependencies(
                select_template=select_template,
                build_prototype=build_prototype,
                evaluate_product=evaluate_product,
                revise_product_plan=revise_product_plan,
                revise_prototype=revise_prototype,
                scaffold_product=scaffold,
                inspect_product=inspect,
            )
            graph = build_productize_execution_graph(deps)
            initial_state = {
                "selected_proposal": proposal.model_dump(mode="json"),
                "papers": papers,
                "research_synthesis": research_synthesis,
                "revision_count": 0,
                "max_revisions": 1,
                "revision_history": [],
                "errors": [],
            }
            self._append_event(
                run_id,
                node="revision",
                agent=route_by_action[action],
                event_type="revision_started",
                status="running",
                message=f"Re-running {route_by_action[action]} with revision feedback.",
                payload={"action": action, "instruction": instruction},
            )
            final_state = graph.invoke(initial_state)
            new_plan = ProductPlan.model_validate(final_state.get("product_plan") or {})
            self._store_result(run_id, dict(stored))
            self._append_event(
                run_id,
                node="revision",
                agent=route_by_action[action],
                event_type="revision_completed",
                status="success",
                message=f"Revision completed: {action}.",
                payload={
                    "action": action,
                    "selected_product": new_plan.selected_product,
                },
            )
        except Exception as exc:
            self._append_event(
                run_id,
                node="revision",
                agent="Workbench Runner",
                event_type="revision_failed",
                status="failed",
                message=f"Revision rerun failed: {exc}",
                payload={"error": str(exc)},
            )

    def _client_for_run(self, run_id: str) -> LLMClient:
        """Build an LLMClient for revision reruns from stored run config."""
        run = self.get_run(run_id)
        if run is None:
            raise ValueError("Run not found")
        request = self._request_from_run(run)
        return LLMClient(
            api_key=resolve_key(request.api_key, request.base_url),
            base_url=request.base_url or None,
            model=request.model or None,
            mock_mode=request.mock_mode,
        )

    def get_action(self, action_id: str) -> ActionRequest | None:
        with self._lock:
            for actions in self._actions.values():
                for action in actions:
                    if action.action_id == action_id:
                        return deepcopy(action)
        return None

    def approve_action(self, action_id: str) -> ActionRequest | None:
        action = self._update_action_status(action_id, "approved")
        if action is not None:
            self._append_event(
                action.run_id,
                node="runner_review",
                agent="Workbench",
                event_type="action_approved",
                status="success",
                message=f"Approved action {action.action_id}.",
                payload={"action_id": action.action_id, "tool": action.tool},
            )
        return action

    def reject_action(self, action_id: str) -> ActionRequest | None:
        action = self._update_action_status(action_id, "rejected")
        if action is not None:
            self._append_event(
                action.run_id,
                node="runner_review",
                agent="Workbench",
                event_type="action_rejected",
                status="failed",
                message=f"Rejected action {action.action_id}.",
                payload={"action_id": action.action_id, "tool": action.tool},
            )
            self._finalize_run_after_review_actions(action.run_id)
        return action

    def edit_action(
        self,
        action_id: str,
        request: ActionEditRequest,
    ) -> ActionRequest | None:
        with self._lock:
            for actions in self._actions.values():
                for index, action in enumerate(actions):
                    if action.action_id == action_id:
                        if action.tool != "run_command":
                            raise ValueError("Only command actions can be edited.")
                        if action.execution_status != "not_started":
                            raise ValueError("Executed actions cannot be edited.")
                        if action.status == "rejected":
                            raise ValueError("Rejected actions cannot be edited.")
                        updated = action.model_copy(
                            update={
                                "status": "edited",
                                "edited_command": request.edited_command,
                                "reason": request.reason or action.reason,
                            }
                        )
                        actions[index] = updated
                        self._persist_state_locked()
                        result = deepcopy(updated)
                        break
                else:
                    continue
                break
            else:
                return None
        self._append_event(
            result.run_id,
            node="runner_review",
            agent="Workbench",
            event_type="action_edited",
            status="waiting_review",
            message=f"Edited action {result.action_id}; execution still requires approval.",
            payload={"action_id": result.action_id, "tool": result.tool},
        )
        return result

    def execute_action(self, action_id: str) -> ActionExecutionResult | None:
        with self._lock:
            located = self._locate_action_locked(action_id)
            if located is None:
                return None
            _, index, action = located
            if action.execution_status in {"succeeded", "failed", "blocked"}:
                return self._execution_response_from_action(action)
            if self._runs[action.run_id].status == "cancelled":
                raise ValueError("Run was cancelled.")
            if action.execution_status == "running":
                return self._execution_response_from_action(action)
            if action.status == "rejected":
                raise ValueError("Rejected actions cannot execute.")
            if action.status not in {"pending", "edited", "approved"}:
                raise ValueError("Only pending, edited, or approved actions can execute.")
            if action.tool == "run_command" and not self._action_command(action):
                raise ValueError("Command action is missing a command.")
            if action.tool == "apply_patch" and not action.patch_id:
                raise ValueError("Patch action is missing a patch id.")
            was_approved = action.status == "approved"
            updated = action.model_copy(
                update={
                    "status": "approved",
                    "execution_status": "running",
                    "execution_result": {},
                }
            )
            self._actions[updated.run_id][index] = updated
            self._persist_state_locked()

        if not was_approved:
            self._append_event(
                updated.run_id,
                node="runner_review",
                agent="Workbench",
                event_type="action_approved",
                status="success",
                message=f"Approved action {updated.action_id}.",
                payload={"action_id": updated.action_id, "tool": updated.tool},
            )
        self._append_event(
            updated.run_id,
            node="runner_execution",
            agent="Workbench Runner",
            event_type="action_execution_started",
            status="running",
            message=f"Executing {updated.tool} action {updated.action_id}.",
            payload={"action_id": updated.action_id, "tool": updated.tool},
        )

        if updated.tool == "apply_patch":
            return self._execute_patch_action(updated)
        return self._execute_command_action(updated)

    def run_pipeline_now(
        self,
        run_id: str,
        request: RunCreateRequest,
    ) -> RunRecord | None:
        """Run the selected PaperPilot pipeline and persist status/events."""
        current = self.get_run(run_id)
        if current is None or current.status == "cancelled":
            return current
        self._append_event(
            run_id,
            node="agent_runtime",
            agent="Workbench Runner",
            event_type="pipeline_started",
            status="running",
            message="Starting PaperPilot agent pipeline.",
        )
        try:
            result = self._execute_pipeline(run_id, request)
        except Exception as exc:
            with self._lock:
                if self._runs[run_id].status == "cancelled":
                    return deepcopy(self._runs[run_id])
                message = str(exc) or type(exc).__name__
                result_summary = {"pipeline_status": "failed", "errors": [message]}
                self._store_result(run_id, result_summary)
                self._append_event(
                    run_id,
                    node="agent_runtime",
                    agent="Workbench Runner",
                    event_type="pipeline_failed",
                    status="failed",
                    message=f"Agent pipeline failed: {message}",
                    payload=result_summary,
                )
                return self._update_run_status(
                    run_id,
                    status="failed",
                    summary=f"Agent pipeline failed: {message}",
                    result_summary=result_summary,
                )

        with self._lock:
            if self._runs[run_id].status == "cancelled":
                return deepcopy(self._runs[run_id])
            result_summary = self._summarize_result(result)
            pipeline_status = str(result.get("pipeline_status") or "complete")
            status = self._status_from_pipeline(pipeline_status)
            actions = self._create_actions_from_result(run_id, result, request)
            if actions:
                result_summary["pending_actions"] = len(actions)
                if status == "success":
                    status = "waiting_review"
            summary = self._summary_from_result(request, result_summary, status)
            self._store_result(run_id, result)
            self._append_event(
                run_id,
                node="agent_runtime",
                agent="Workbench Runner",
                event_type="pipeline_finished",
                status=status,
                message=summary,
                payload=result_summary,
            )
            return self._update_run_status(
                run_id,
                status=status,
                summary=summary,
                result_summary=result_summary,
            )

    def _execute_pipeline(
        self,
        run_id: str,
        request: RunCreateRequest,
    ) -> dict[str, Any]:
        if request.mode == "productize":
            pdf_paths = self._effective_pdf_paths(request)
            if not pdf_paths:
                raise ValueError(
                    "At least one local PDF path is required before Productize can run agents."
                )
            missing = [str(path) for path in pdf_paths if not path.is_file()]
            if missing:
                raise FileNotFoundError(f"PDF file not found: {missing[0]}")
            primary_pdf_path = pdf_paths[0]
        else:
            primary_pdf_path = PROJECT_ROOT / Path(request.pdf_path).expanduser()
            if not request.pdf_path.strip():
                raise ValueError(
                    "A local PDF path is required before the Workbench can run agents."
                )
            if not primary_pdf_path.is_file():
                raise FileNotFoundError(f"PDF file not found: {primary_pdf_path}")

        client = LLMClient(
            api_key=resolve_key(request.api_key, request.base_url),
            base_url=request.base_url or None,
            model=request.model or None,
            mock_mode=self._effective_mock_mode(request),
        )

        def progress(stage: str) -> None:
            if self.get_run(run_id).status == "cancelled":
                raise ValueError("Workflow cancelled")
            node = self._graph_node_for_progress_stage(stage, request.mode)
            self._append_event(
                run_id,
                node=node,
                agent="PaperPilot Agent",
                event_type="node_started",
                status="running",
                message=stage,
                payload={"graph": request.mode, "node": node},
            )

        if request.mode == "productize":
            return self._execute_productize(
                run_id,
                primary_pdf_path,
                request,
                client,
                progress,
            )
        return self._execute_reproduce(run_id, primary_pdf_path, request, client, progress)

    @staticmethod
    def _effective_pdf_paths(request: RunCreateRequest) -> list[Path]:
        raw_paths = request.pdf_paths or ([request.pdf_path] if request.pdf_path else [])
        seen: set[str] = set()
        paths: list[Path] = []
        for raw_path in raw_paths:
            normalized = str(raw_path).strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            paths.append(PROJECT_ROOT / Path(normalized).expanduser())
        return paths

    @staticmethod
    def _graph_node_for_progress_stage(stage: str, mode: str) -> str:
        message = stage.lower()
        if mode == "productize":
            if "extracting capability" in message:
                return "capability_cards"
            if "composing paper capabilities" in message:
                return "capability_map"
            if "inspecting generated product" in message:
                return "scaffold"
            if "capability card" in message:
                return "capability_cards"
            if "capability map" in message:
                return "capability_map"
            if "composition" in message:
                return "method_composition"
            if "jtbd" in message:
                return "jtbd"
            if "prd" in message or "product planner" in message:
                return "prd"
            if "mvp" in message or "moscow" in message:
                return "mvp"
            if "evaluation" in message or "evaluator" in message:
                return "evaluation"
            if "scaffold" in message:
                return "scaffold"
            if "selecting product template" in message:
                return "prototype"
            if "prototype" in message:
                return "prototype"
            if "revision" in message:
                return "revision"
            return "parse"

        if "research understanding" in message:
            return "research_evidence"
        if "repository" in message:
            return "repo_evidence"
        if "reproduction planner" in message or "command plan" in message:
            return "planning"
        if "implementation" in message or "generating code" in message:
            return "implementation"
        if "review" in message:
            return "review"
        if "diagnosis" in message or "execution" in message:
            return "diagnosis"
        if "report" in message or "output" in message:
            return "outputs"
        return "parse"

    @staticmethod
    def _execute_reproduce(
        run_id: str,
        pdf_path: Path,
        request: RunCreateRequest,
        client: LLMClient,
        progress: Any,
    ) -> dict[str, Any]:
        from main import run_paperpilot

        generate_code = request.goal != "understand paper"

        return run_paperpilot(
            pdf_path=str(pdf_path),
            github_url=request.github_url.strip(),
            hardware=request.hardware,
            gpu_info=request.gpu_info.strip(),
            goal=request.goal,
            llm_client=client,
            progress_callback=progress,
            user_idea=request.task.strip(),
            paper_name=pdf_path.stem.replace(" ", "_")[:80],
            generate_code=generate_code,
            implementation_model=request.implementation_model.strip(),
            output_dir=WORKSPACE_DIR / "runs" / run_id / "outputs",
        )

    def _execute_productize(
        self,
        run_id: str,
        pdf_path: Path,
        request: RunCreateRequest,
        client: LLMClient,
        progress: Any,
    ) -> dict[str, Any]:
        from main import run_paperpilot
        from pipeline.productize_pipeline import generate_proposals

        papers: list[dict[str, Any]] = []
        source_analysis: list[dict[str, Any]] = []
        for index, current_pdf_path in enumerate(
            self._effective_pdf_paths(request) or [pdf_path],
            1,
        ):
            progress(
                "Analyzing paper before Productize pipeline "
                f"({index})"
            )
            try:
                analysis = run_paperpilot(
                    pdf_path=str(current_pdf_path),
                    github_url=request.github_url.strip(),
                    hardware=request.hardware,
                    gpu_info=request.gpu_info.strip(),
                    goal="run official demo",
                    llm_client=client,
                    progress_callback=progress,
                    user_idea=request.task.strip(),
                    paper_name=current_pdf_path.stem.replace(" ", "_")[:80],
                    generate_code=False,
                    output_dir=WORKSPACE_DIR / "runs" / run_id / "papers" / str(index),
                )
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                analysis = {
                    "pipeline_status": "failed",
                    "paper_info": (
                        f"Analysis failed for {current_pdf_path.name}: {message}"
                    ),
                    "method_info": "",
                    "repo_info": "",
                    "repo_path": "",
                    "repo_source": "",
                    "errors": [message],
                }
            papers.append(
                {
                    "paper_id": f"paper-{index}",
                    "title": current_pdf_path.stem,
                    "paper_info": analysis.get("paper_info", ""),
                    "method_info": analysis.get("method_info", ""),
                    "repo_info": analysis.get("repo_info", ""),
                    "repo_path": analysis.get("repo_path", ""),
                    "repo_source": analysis.get("repo_source", ""),
                    "errors": analysis.get("errors", []),
                }
            )
            source_analysis.append(self._summarize_result(analysis))

        progress("Generating Productize proposals for review")
        proposals, result = generate_proposals(
            papers=papers,
            target_user=request.target_user.strip() or "PaperPilot users",
            product_goal=request.product_goal.strip() or request.task.strip(),
            llm_client=client,
            progress_callback=progress,
            user_idea=request.task.strip(),
        )
        review_proposals = [
            proposal.model_dump(mode="json")
            for proposal in proposals[:3]
        ]
        if not review_proposals:
            result["pipeline_status"] = "failed"
            result.setdefault("errors", []).append("No product proposals were generated.")
            result["papers"] = papers
            result["source_analysis"] = source_analysis
            return result
        result.update(
            {
                "pipeline_status": "proposal_review",
                "productize_stage": "proposal_review",
                "productize_proposals": review_proposals,
                "papers": papers,
                "source_analysis": source_analysis,
                "preferred_type": request.preferred_type or "auto",
                "target_user": request.target_user.strip() or "PaperPilot users",
                "product_goal": request.product_goal.strip() or request.task.strip(),
                "llm_config": {
                    "base_url": request.base_url,
                    "model": request.model,
                    "mock_mode": self._effective_mock_mode(request),
                },
            }
        )
        return result

    def execute_productize_proposal(
        self,
        run_id: str,
        proposal_index: int,
        *,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        mock_mode: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if run_id in self._proposals_in_progress:
                raise ValueError("A proposal is already being generated for this run.")
            run = self._runs.get(run_id)
            if run is not None and run.status == "cancelled":
                raise ValueError("Run was cancelled.")
            self._proposals_in_progress.add(run_id)
        try:
            return self._execute_selected_proposal(run_id, proposal_index, api_key=api_key,
                        base_url=base_url, model=model, mock_mode=mock_mode)
        finally:
            with self._lock:
                self._proposals_in_progress.discard(run_id)

    def _execute_selected_proposal(
        self,
        run_id: str,
        proposal_index: int,
        *,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        mock_mode: bool | None = None,
    ) -> dict[str, Any]:
        from pipeline.productize_pipeline import execute_proposal

        run = self.get_run(run_id)
        if run is None:
            raise ValueError("Run not found")
        if run.mode != "productize":
            raise ValueError("Proposal execution is only supported for productize runs.")
        stored = self.get_result(run_id)
        if not stored:
            raise ValueError("Productize proposal result is not available.")
        proposals = stored.get("productize_proposals")
        if not isinstance(proposals, list) or not proposals:
            raise ValueError("No productize proposals are available for execution.")
        if proposal_index < 0 or proposal_index >= len(proposals):
            raise ValueError("Proposal index is out of range.")

        proposal = ProductProposal.model_validate(proposals[proposal_index])
        llm_config = stored.get("llm_config") if isinstance(stored.get("llm_config"), dict) else {}
        run_llm_config = self._llm_configs.get(run_id, {})
        effective_base_url = (
            base_url.strip()
            or str(run_llm_config.get("base_url") or "")
            or str(llm_config.get("base_url") or "")
        )
        effective_api_key = api_key.strip()
        session_endpoint = str(run_llm_config.get("base_url") or "").rstrip("/")
        if not effective_api_key and effective_base_url.rstrip("/") == session_endpoint:
            effective_api_key = str(run_llm_config.get("api_key") or "")
        effective_model = (
            model.strip()
            or str(run_llm_config.get("model") or "")
            or str(llm_config.get("model") or "")
        )
        effective_mock_mode = (
            mock_mode
            if mock_mode is not None
            else (
                bool(run_llm_config["mock_mode"])
                if "mock_mode" in run_llm_config
                else bool(llm_config.get("mock_mode", True))
            )
        )
        client = LLMClient(
            api_key=resolve_key(effective_api_key, effective_base_url),
            base_url=effective_base_url or None,
            model=effective_model or None,
            mock_mode=effective_mock_mode,
        )
        result = execute_proposal(
            proposal=proposal,
            papers=list(stored.get("papers") or []),
            research_synthesis=dict(stored.get("research_synthesis") or {}),
            preferred_type=str(stored.get("preferred_type") or "auto"),
            repo_path=self._repo_path_from_papers(list(stored.get("papers") or [])),
            output_dir=WORKSPACE_DIR / "runs" / run_id / "generated_product",
            llm_client=client,
            progress_callback=lambda stage: self._append_event(
                run_id,
                node=self._graph_node_for_progress_stage(stage, "productize"),
                agent="PaperPilot Agent",
                event_type="node_started",
                status="running",
                message=stage,
                payload={"graph": "productize"},
            ),
        )
        result["productize_stage"] = "executed"
        result["selected_proposal"] = proposal.model_dump(mode="json")
        result["productize_proposals"] = proposals
        result["source_analysis"] = stored.get("source_analysis") or []
        self._store_result(run_id, result)

        result_summary = self._summarize_result(result)
        pipeline_status = str(result.get("pipeline_status") or "complete")
        status = self._status_from_pipeline(pipeline_status)
        self._append_event(
            run_id,
            node="agent_runtime",
            agent="Workbench Runner",
            event_type="proposal_executed",
            status=status,
            message=(
                f"Executed product proposal: {proposal.product_name}."
            ),
            payload=result_summary,
        )
        self._update_run_status(
            run_id,
            status=status,
            summary=self._summary_from_result(
                RunCreateRequest(mode="productize"),
                result_summary,
                status,
            ),
            result_summary=result_summary,
        )
        return result

    @staticmethod
    def _repo_path_from_papers(papers: list[dict[str, Any]]) -> str:
        for paper in papers:
            repo_path = str(paper.get("repo_path") or "").strip()
            if repo_path:
                return repo_path
        return ""

    def _execute_command_action(self, action: ActionRequest) -> ActionExecutionResult:
        command = self._action_command(action)
        try:
            result = command_service.run_command(
                action.run_id,
                CommandRunRequest(
                    command=command,
                    cwd=action.cwd or ".",
                    mode=action.execution_mode,
                ),
            )
        except (FileNotFoundError, PermissionError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            return self._record_action_execution(
                action.action_id,
                execution_status="failed",
                message=f"Command validation failed: {message}",
                result={"error": message},
            )

        if result.blocked_reason:
            return self._record_action_execution(
                action.action_id,
                execution_status="blocked",
                message=f"Command was blocked by policy: {result.blocked_reason}",
                result=result.model_dump(mode="json"),
                command_result=result,
                blocked_reason=result.blocked_reason,
            )

        success = bool(result.executed and result.exit_code == 0)
        return self._record_action_execution(
            action.action_id,
            execution_status="succeeded" if success else "failed",
            message=(
                "Command completed successfully."
                if success
                else "Command execution finished with a failure result."
            ),
            result=result.model_dump(mode="json"),
            command_result=result,
        )

    def _execute_patch_action(self, action: ActionRequest) -> ActionExecutionResult:
        try:
            result = patch_service.apply_patch(action.patch_id)
        except (FileNotFoundError, PermissionError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            return self._record_action_execution(
                action.action_id,
                execution_status="failed",
                message=f"Patch validation failed: {message}",
                result={"error": message},
            )
        if result is None:
            return self._record_action_execution(
                action.action_id,
                execution_status="failed",
                message=f"Patch proposal not found: {action.patch_id}",
                result={"patch_id": action.patch_id, "applied": False},
            )

        syntax_event_type = (
            "syntax_check_passed"
            if result.syntax_ok
            else "syntax_check_failed"
        )
        syntax_status = "success" if result.syntax_ok else "failed"
        self._append_event(
            action.run_id,
            node="patch_apply",
            agent="Workbench Runner",
            event_type="patch_applied" if result.applied else "patch_rejected",
            status="success" if result.applied else "failed",
            message=result.message,
            payload=result.model_dump(mode="json"),
        )
        self._append_event(
            action.run_id,
            node="patch_apply",
            agent="Workbench Runner",
            event_type=syntax_event_type,
            status=syntax_status,
            message=(
                f"Syntax check passed for {result.path}."
                if result.syntax_ok
                else f"Syntax check failed for {result.path}."
            ),
            payload={
                "patch_id": result.patch_id,
                "path": result.path,
                "syntax_ok": result.syntax_ok,
                "syntax_failures": result.syntax_failures,
            },
        )
        return self._record_action_execution(
            action.action_id,
            execution_status="succeeded" if result.applied else "failed",
            message=result.message,
            result=result.model_dump(mode="json"),
            patch_result=result,
        )

    def _record_action_execution(
        self,
        action_id: str,
        *,
        execution_status: str,
        message: str,
        result: dict[str, Any],
        command_result: CommandRunResult | None = None,
        patch_result: PatchApplyResult | None = None,
        blocked_reason: str | None = None,
    ) -> ActionExecutionResult:
        with self._lock:
            located = self._locate_action_locked(action_id)
            if located is None:
                raise ValueError("Action not found while recording execution.")
            _, index, action = located
            updated = action.model_copy(
                update={
                    "execution_status": execution_status,
                    "execution_result": result,
                }
            )
            self._actions[updated.run_id][index] = updated
            self._persist_state_locked()
            response = ActionExecutionResult(
                action=deepcopy(updated),
                message=message,
                execution_status=execution_status,
                command_result=command_result,
                patch_result=patch_result,
                blocked_reason=blocked_reason,
            )

        if execution_status == "blocked":
            event_type = "action_policy_blocked"
            event_status = "failed"
        elif execution_status == "succeeded":
            event_type = "action_execution_succeeded"
            event_status = "success"
        else:
            event_type = "action_execution_failed"
            event_status = "failed"
        self._append_event(
            updated.run_id,
            node="runner_execution",
            agent="Workbench Runner",
            event_type=event_type,
            status=event_status,
            message=message,
            payload={
                "action_id": updated.action_id,
                "tool": updated.tool,
                "execution_status": execution_status,
                "result": result,
            },
        )
        self._finalize_run_after_review_actions(updated.run_id)
        return response

    def _finalize_run_after_review_actions(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run.status != "waiting_review":
                return
            actions = self._actions.get(run_id, [])
            if not actions:
                return
            pending_actions = [
                action for action in actions
                if self._action_needs_review_resolution(action)
            ]
            result_summary = deepcopy(run.result_summary)
            result_summary["pending_actions"] = len(pending_actions)
            if pending_actions:
                self._runs[run_id] = run.model_copy(
                    update={
                        "updated_at": utc_now(),
                        "result_summary": result_summary,
                    }
                )
                self._persist_state_locked()
                return

            failed_actions = [
                action for action in actions
                if action.status == "rejected"
                or action.execution_status in {"failed", "blocked"}
            ]
            final_status = "failed" if failed_actions else "success"
            pipeline_status = str(result_summary.get("pipeline_status") or "complete")
            summary = (
                f"{run.mode} review action failed; inspect runner output."
                if failed_actions
                else f"{run.mode} agent pipeline completed after review ({pipeline_status})."
            )
            self._runs[run_id] = run.model_copy(
                update={
                    "status": final_status,
                    "summary": summary,
                    "updated_at": utc_now(),
                    "result_summary": result_summary,
                }
            )
            stored_result = self._results.get(run_id)
            if isinstance(stored_result, dict):
                stored_result["pending_actions"] = len(pending_actions)
            self._persist_state_locked()

        self._append_review_resolved_event(
            run_id,
            status=final_status,
            message=summary,
            payload=result_summary,
        )

    @staticmethod
    def _action_needs_review_resolution(action: ActionRequest) -> bool:
        if action.status in {"pending", "edited"}:
            return True
        if action.status == "approved":
            return action.execution_status in {"not_started", "running"}
        return False

    def _append_review_resolved_event(
        self,
        run_id: str,
        *,
        status: str,
        message: str,
        payload: dict[str, Any],
    ) -> None:
        with self._lock:
            already_recorded = any(
                event.event_type == "review_actions_resolved"
                for event in self._events.get(run_id, [])
            )
        if already_recorded:
            return
        self._append_event(
            run_id,
            node="outputs",
            agent="Workbench Runner",
            event_type="review_actions_resolved",
            status=status,
            message=message,
            payload=payload,
        )

    def _execution_response_from_action(
        self,
        action: ActionRequest,
    ) -> ActionExecutionResult:
        command_result = None
        patch_result = None
        if action.execution_result:
            if action.tool == "run_command":
                try:
                    command_result = CommandRunResult.model_validate(
                        action.execution_result
                    )
                except ValueError:
                    command_result = None
            elif action.tool == "apply_patch":
                try:
                    patch_result = PatchApplyResult.model_validate(
                        action.execution_result
                    )
                except ValueError:
                    patch_result = None
        message = (
            "Action execution is already recorded."
            if action.execution_status != "running"
            else "Action execution is already in progress."
        )
        return ActionExecutionResult(
            action=deepcopy(action),
            message=message,
            execution_status=action.execution_status,
            command_result=command_result,
            patch_result=patch_result,
            blocked_reason=(
                str(action.execution_result.get("blocked_reason"))
                if action.execution_result.get("blocked_reason")
                else None
            ),
        )

    def _create_actions_from_result(
        self,
        run_id: str,
        result: dict[str, Any],
        request: RunCreateRequest,
    ) -> list[ActionRequest]:
        actions: list[ActionRequest] = []
        command_action = self._command_action_from_result(run_id, result, request)
        if command_action is not None:
            actions.append(command_action)
        actions.extend(self._patch_actions_from_result(run_id, result))
        if not actions:
            return []

        with self._lock:
            if self._actions.get(run_id):
                return []
            self._actions[run_id] = deepcopy(actions)
            self._persist_state_locked()

        for action in actions:
            self._append_event(
                run_id,
                node="runner_review",
                agent=action.agent,
                event_type="human_review_required",
                status="waiting_review",
                message=f"Action {action.action_id} requires review: {action.reason}",
                payload=action.model_dump(mode="json"),
            )
        return actions

    def _command_action_from_result(
        self,
        run_id: str,
        result: dict[str, Any],
        request: RunCreateRequest,
    ) -> ActionRequest | None:
        command = ""
        reason = ""
        bundle = result.get("implementation_bundle")
        if isinstance(bundle, dict):
            command = str(bundle.get("smoke_test_command") or "").strip()
            if command:
                reason = "Run the generated implementation smoke test from pipeline output."

        if not command:
            for raw_plan in result.get("command_plans") or []:
                if not isinstance(raw_plan, dict):
                    continue
                candidate = str(raw_plan.get("command") or "").strip()
                if candidate:
                    command = candidate
                    reason = str(
                        raw_plan.get("purpose")
                        or "Review the concrete command proposed by the reproduction plan."
                    )
                    break

        if not command:
            command = self._first_run_script_command(str(result.get("run_sh") or ""))
            if command:
                reason = "Review the first concrete command from generated run.sh."

        if not command:
            return None

        plan = plan_command(command)
        risk = str(plan.risk_level or "medium").lower()
        if risk not in {"low", "medium", "high", "blocked"}:
            risk = "medium"
        cwd = self._display_cwd(
            str(
                result.get("generated_repo_path")
                or result.get("repo_path")
                or "."
            )
        )
        execution_mode = "safe" if risk == "low" else "review"
        if not reason:
            reason = plan.blocked_reason or "Review command before execution."
        return ActionRequest(
            action_id=f"act_{uuid4().hex[:12]}",
            run_id=run_id,
            agent="Reproduction Planner Agent",
            tool="run_command",
            command=command,
            cwd=cwd,
            execution_mode=execution_mode,
            risk=risk,  # type: ignore[arg-type]
            reason=reason,
            files=[],
            risk_reason=plan.blocked_reason or reason,
            expected_effect=(
                "Execute the generated reproduction command and capture stdout, stderr, and exit code."
            ),
        )

    def _patch_actions_from_result(
        self,
        run_id: str,
        result: dict[str, Any],
    ) -> list[ActionRequest]:
        raw_specs: list[Any] = []
        if result.get("patch_id"):
            raw_specs.append(result)
        if isinstance(result.get("patch_proposal"), dict):
            raw_specs.append(result["patch_proposal"])
        if isinstance(result.get("patch_proposals"), list):
            raw_specs.extend(result["patch_proposals"])
        if isinstance(result.get("code_patch_bundle"), dict):
            bundle = result["code_patch_bundle"]
            if isinstance(bundle.get("patches"), list):
                raw_specs.extend(bundle["patches"])

        actions: list[ActionRequest] = []
        for spec in raw_specs:
            if not isinstance(spec, dict):
                continue
            patch_id = str(spec.get("patch_id") or "").strip()
            patch = patch_service.get_patch(patch_id) if patch_id else None
            if patch is None and spec.get("path") and "new_content" in spec:
                patch = patch_service.propose_patch(
                    run_id,
                    PatchProposeRequest(
                        path=str(spec["path"]),
                        new_content=str(spec.get("new_content") or ""),
                        reason=str(spec.get("reason") or ""),
                    ),
                )
            if patch is None or patch.run_id != run_id:
                continue
            actions.append(
                ActionRequest(
                    action_id=f"act_{uuid4().hex[:12]}",
                    run_id=run_id,
                    agent=str(spec.get("agent") or "Prototype Builder Agent"),
                    tool="apply_patch",
                    patch_id=patch.patch_id,
                    path=patch.path,
                    risk="medium",
                    reason=str(
                        spec.get("reason")
                        or patch.reason
                        or "Apply generated patch proposal."
                    ),
                    files=[patch.path],
                    risk_reason=str(
                        spec.get("risk_reason")
                        or "Patch modifies generated workspace files and requires review."
                    ),
                    expected_effect=str(
                        spec.get("expected_effect")
                        or "Apply the patch and run syntax checks before continuing."
                    ),
                )
            )
        return actions

    @staticmethod
    def _action_command(action: ActionRequest) -> str:
        if action.edited_command.strip():
            return action.edited_command.strip()
        return action.command.strip()

    @staticmethod
    def _display_cwd(raw_cwd: str) -> str:
        if not raw_cwd.strip():
            return "."
        path = Path(raw_cwd).expanduser()
        if not path.is_absolute():
            return raw_cwd
        resolved = path.resolve()
        try:
            return resolved.relative_to(PROJECT_ROOT).as_posix() or "."
        except ValueError:
            return str(resolved)

    @staticmethod
    def _first_run_script_command(script: str) -> str:
        for line in script.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#") or stripped.startswith("#!"):
                continue
            if stripped.startswith("set ") or stripped.startswith("conda "):
                continue
            if "<" in stripped or "TODO" in stripped:
                continue
            if not stripped.startswith(("python ", "pip ", "bash ", "sh ")):
                continue
            return stripped
        return ""

    def _locate_action_locked(
        self,
        action_id: str,
    ) -> tuple[str, int, ActionRequest] | None:
        for run_id, actions in self._actions.items():
            for index, action in enumerate(actions):
                if action.action_id == action_id:
                    return run_id, index, action
        return None

    def _append_event(
        self,
        run_id: str,
        *,
        node: str,
        agent: str,
        event_type: str,
        status: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        event = WorkbenchEvent(
            event_id=f"evt_{uuid4().hex[:10]}",
            run_id=run_id,
            node=node,
            agent=agent,
            event_type=event_type,
            status=status,
            message=message,
            payload=payload or {},
            created_at=utc_now(),
        )
        with self._lock:
            self._events.setdefault(run_id, []).append(event)
            event_service.emit(event)

    def _update_run_status(
        self,
        run_id: str,
        *,
        status: str,
        summary: str,
        result_summary: dict[str, Any] | None = None,
    ) -> RunRecord | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            updated = run.model_copy(
                update={
                    "status": status,
                    "summary": summary,
                    "updated_at": utc_now(),
                    "result_summary": result_summary or run.result_summary,
                }
            )
            self._runs[run_id] = updated
            self._persist_state_locked()
            return deepcopy(updated)

    def _store_result(self, run_id: str, result: dict[str, Any]) -> None:
        with self._lock:
            self._results[run_id] = deepcopy(result)
            self._persist_state_locked()

    @staticmethod
    def _status_from_pipeline(pipeline_status: str) -> str:
        if pipeline_status == "failed":
            return "failed"
        if pipeline_status in {"degraded", "hitl_paused", "proposal_review"}:
            return "waiting_review"
        return "success"

    @staticmethod
    def _summarize_result(result: dict[str, Any]) -> dict[str, Any]:
        errors = result.get("errors") or []
        scaffold = result.get("scaffold_result") or {}
        return {
            "pipeline_status": str(result.get("pipeline_status") or "complete"),
            "errors": list(errors[:5]) if isinstance(errors, list) else [str(errors)],
            "llm_attempts": int(result.get("llm_attempts") or 0),
            "llm_failures": int(result.get("llm_failures") or 0),
            "report_ready": bool(result.get("report")),
            "run_script_ready": bool(result.get("run_sh")),
            "generated_files": len(result.get("generated_files") or []),
            "reproduce_output_dir": InMemoryRunService._relative_output_dir(result),
            "generated_code_output_dir": InMemoryRunService._relative_path(
                str(result.get("generated_code_output_dir") or "")
            ),
            "product_output_dir": str(scaffold.get("output_dir") or ""),
        }

    @staticmethod
    def _relative_output_dir(result: dict[str, Any]) -> str:
        output_files = result.get("output_files")
        if not isinstance(output_files, dict):
            return ""
        for key in ("report", "reproduction_plan", "run_script"):
            raw_path = str(output_files.get(key) or "").strip()
            if raw_path:
                return InMemoryRunService._relative_path(str(Path(raw_path).parent))
        return ""

    @staticmethod
    def _relative_path(raw_path: str) -> str:
        if not raw_path.strip():
            return ""
        path = Path(raw_path).expanduser()
        resolved = path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()
        try:
            return resolved.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            return str(resolved)

    @staticmethod
    def _summary_from_result(
        request: RunCreateRequest,
        result_summary: dict[str, Any],
        status: str,
    ) -> str:
        pipeline_status = result_summary.get("pipeline_status", "complete")
        if status == "failed":
            return f"{request.mode} agent pipeline failed."
        if (
            request.mode == "productize"
            and status == "waiting_review"
            and pipeline_status == "proposal_review"
        ):
            return "Product proposals are ready; choose one to scaffold."
        if status == "waiting_review":
            return f"{request.mode} agent pipeline completed with review items."
        return f"{request.mode} agent pipeline completed ({pipeline_status})."

    def _update_action_status(
        self,
        action_id: str,
        status: str,
    ) -> ActionRequest | None:
        with self._lock:
            for actions in self._actions.values():
                for index, action in enumerate(actions):
                    if action.action_id == action_id:
                        updated = action.model_copy(update={"status": status})
                        actions[index] = updated
                        self._persist_state_locked()
                        return deepcopy(updated)
        return None


run_service = InMemoryRunService()
