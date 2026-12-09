"""Discover and read generated documents through the workbench file policy."""

from itertools import islice
from pathlib import Path

from backend.schemas import ArtifactContent, ArtifactSummary
from backend.services.file_service import FileService, file_service, visible_files
from config import PROJECT_ROOT


class ArtifactService:
    def __init__(
        self,
        *,
        project_root: Path = PROJECT_ROOT,
        artifact_roots: list[Path] | None = None,
    ):
        self.files = (
            FileService(project_root=project_root)
            if artifact_roots is not None
            else file_service
        )
        self.artifact_roots = artifact_roots

    def _roots(self, run_id: str) -> list[Path]:
        if self.artifact_roots is not None:
            return self.artifact_roots
        return self.files.roots_for_run(run_id, outputs_only=True)

    def list_artifacts(
        self,
        run_id: str,
        limit: int = 80,
        prefixes: list[str] | None = None,
        offset: int = 0,
    ) -> list[ArtifactSummary]:
        roots = self._roots(run_id)
        if prefixes is not None:
            requested = [(self.files.project_root / p).resolve() for p in prefixes]
            roots = [
                p for p in requested if any(p.is_relative_to(root) for root in roots)
            ]
        artifacts = []
        for path in islice(visible_files(roots), offset, offset + limit):
            relative = path.relative_to(self.files.project_root).as_posix()
            try:
                size = path.stat().st_size
            except FileNotFoundError:
                continue
            artifacts.append(
                ArtifactSummary(
                    artifact_id=relative,
                    run_id=run_id,
                    name=path.name,
                    kind=self._kind_for(path),
                    path=relative,
                    size_bytes=size,
                )
            )
        return artifacts

    def read_artifact(
        self, artifact_id: str, *, run_id: str = "", max_chars: int = 80_000
    ) -> ArtifactContent:
        item = self.files.preview(artifact_id, self._roots(run_id), max_chars)
        return ArtifactContent(artifact_id=item.path, **item.model_dump())

    @staticmethod
    def _kind_for(path: Path) -> str:
        name = path.name.lower()
        if name == "run.sh":
            return "runner"
        if "report" in name:
            return "report"
        if "plan" in name or "prd" in name or "spec" in name:
            return "plan"
        if path.suffix.lower() == ".py":
            return "code"
        return "artifact"


artifact_service = ArtifactService()
