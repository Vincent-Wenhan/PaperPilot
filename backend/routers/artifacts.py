"""Artifact endpoints for generated reports, plans, and product bundles."""

from __future__ import annotations

from fastapi import APIRouter, Query

from backend.errors import NotFoundError
from backend.schemas import ArtifactContent, ArtifactSummary
from backend.services.artifact_service import artifact_service

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])


@router.get("/{run_id}", response_model=list[ArtifactSummary])
def list_artifacts(run_id: str, offset: int = Query(0, ge=0), limit: int = Query(80, ge=1, le=200)) -> list[ArtifactSummary]:
    return artifact_service.list_artifacts(run_id=run_id, offset=offset, limit=limit)


@router.get("/{run_id}/{artifact_id:path}", response_model=ArtifactContent)
def read_artifact(run_id: str, artifact_id: str) -> ArtifactContent:
    try:
        return artifact_service.read_artifact(artifact_id, run_id=run_id)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise NotFoundError("Artifact unavailable") from exc

