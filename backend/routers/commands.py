"""Reviewed command endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from backend.errors import InvalidArgumentError, PermissionDeniedError, NotFoundError
from backend.services.run_service import run_service
from backend.services.file_service import file_service
from tools.file_tools import resolve_allowed_path
from backend.schemas import (
    CommandReviewRequest,
    CommandReviewResult,
    CommandRunRequest,
    CommandRunResult,
)
from backend.services.command_service import command_service

router = APIRouter(prefix="/api/commands", tags=["commands"])


@router.post("/{run_id}/review", response_model=CommandReviewResult)
def review_command(run_id: str, request: CommandReviewRequest) -> CommandReviewResult:
    try:
        roots = file_service.roots_for_run(run_id)
        if request.cwd != ".":
            resolve_allowed_path(file_service.project_root / request.cwd, roots)
        return command_service.review_command(run_id, request)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise InvalidArgumentError(str(exc)) from exc


@router.post("/{run_id}/run", response_model=CommandRunResult)
def run_command(run_id: str, request: CommandRunRequest) -> CommandRunResult:
    try:
        if run_service.get_run(run_id) is None:
            raise NotFoundError("Run not found")
        if request.command.strip() != "python --version":
            raise PermissionDeniedError(
                "Approve the run's proposed action to execute a command."
            )
        return command_service.run_command(run_id, request)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise InvalidArgumentError(str(exc)) from exc


@router.get("/{run_id}/result", response_model=list[CommandRunResult])
def get_command_results(run_id: str) -> list[CommandRunResult]:
    if run_service.get_run(run_id) is None:
        raise NotFoundError("Run not found")
    return command_service.list_results(run_id)
