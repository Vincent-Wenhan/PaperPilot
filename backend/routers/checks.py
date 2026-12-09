"""Static check endpoints for generated files."""

from __future__ import annotations

from fastapi import APIRouter

from backend.errors import InvalidArgumentError
from backend.schemas import SyntaxCheckRequest, SyntaxCheckResult
from backend.services.check_service import CheckService
from backend.services.file_service import file_service

router = APIRouter(prefix="/api/checks", tags=["checks"])


@router.post("/{run_id}/syntax", response_model=SyntaxCheckResult)
def syntax_check(run_id: str, request: SyntaxCheckRequest) -> SyntaxCheckResult:
    checks = CheckService(check_roots=file_service.roots_for_run(run_id))
    try:
        return checks.syntax_check(request)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise InvalidArgumentError(str(exc)) from exc

