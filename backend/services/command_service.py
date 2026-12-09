"""Reviewed command service backed by the existing PaperPilot Runner policy."""

from __future__ import annotations

import asyncio
import platform
import shlex
from copy import deepcopy
from pathlib import Path

from backend.schemas import (
    CommandReviewRequest,
    CommandReviewResult,
    CommandRunRequest,
    CommandRunResult,
)
from config import PROJECT_ROOT
from backend.runtime.docker_runner import ContainerLimits, docker_runner
from backend.services.file_service import file_service
from tools.command_runner import plan_command
from tools.file_tools import resolve_allowed_path


class CommandService:
    def __init__(self, *, project_root: Path = PROJECT_ROOT) -> None:
        self.project_root = Path(project_root).resolve()
        self.command_roots = [self.project_root, self.project_root / "workspace"]
        self._results: dict[str, list[CommandRunResult]] = {}

    def review_command(
        self,
        run_id: str,
        request: CommandReviewRequest,
    ) -> CommandReviewResult:
        cwd = resolve_allowed_path(
            self.project_root / request.cwd,
            self.command_roots,
        )
        plan = plan_command(request.command)
        return CommandReviewResult(
            run_id=run_id,
            command=request.command,
            cwd=cwd.relative_to(self.project_root).as_posix() or ".",
            risk_level=plan.risk_level,
            requires_confirmation=plan.requires_confirmation,
            blocked_reason=plan.blocked_reason,
        )

    def run_command(
        self,
        run_id: str,
        request: CommandRunRequest,
    ) -> CommandRunResult:
        plan = plan_command(request.command)
        result = CommandRunResult(
            run_id=run_id,
            command=request.command,
            cwd=request.cwd,
            mode=request.mode,
            executed=False,
            risk_level=plan.risk_level,
        )
        if plan.blocked_reason:
            result.blocked_reason = plan.blocked_reason
        elif request.command.strip() == "python --version":
            result.executed = True
            result.exit_code = 0
            result.stdout = f"Python {platform.python_version()}"
        elif not docker_runner.available:
            result.blocked_reason = (
                "Install the Docker SDK and start Docker to execute reviewed code."
            )
        else:
            roots = file_service.roots_for_run(run_id)
            cwd = resolve_allowed_path(self.project_root / request.cwd, roots)
            if not cwd.is_dir():
                raise ValueError("A run directory is required.")
            output = asyncio.run(
                docker_runner.run(
                    workspace=cwd,
                    command=shlex.split(request.command),
                    limits=ContainerLimits(timeout_seconds=request.timeout),
                )
            )
            result.mode = "sandbox"
            result.executed = output.exit_code is not None
            result.exit_code = output.exit_code
            result.stdout = output.stdout
            result.stderr = output.stderr
            if not result.executed:
                result.blocked_reason = output.stderr
        self._results.setdefault(run_id, []).append(result)
        return deepcopy(result)

    def list_results(self, run_id: str) -> list[CommandRunResult]:
        return deepcopy(self._results.get(run_id, []))


command_service = CommandService()
