"""Read-only generated-code file endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from backend.errors import NotFoundError
from backend.schemas import FileContent, FileNode
from backend.services.file_service import file_service

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("/{run_id}", response_model=list[FileNode])
def list_files(run_id: str, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500)) -> list[FileNode]:
    return file_service.list_files(run_id=run_id, offset=offset, limit=limit)


@router.get("/{run_id}/content", response_model=FileContent)
def read_file_content(run_id: str, path: str = Query(..., min_length=1)) -> FileContent:
    try:
        return file_service.read_content(path, run_id=run_id)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise NotFoundError("File unavailable") from exc



@router.get("/{run_id}/download", response_class=FileResponse)
def download_file(run_id: str, path: str = Query(..., min_length=1)) -> FileResponse:
    try:
        resolved = file_service.visible_path(path, file_service.roots_for_run(run_id))
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise NotFoundError("File unavailable") from exc
    return FileResponse(resolved, filename=resolved.name, media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
