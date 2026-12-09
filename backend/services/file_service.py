"""Discover and preview text files within the selected run's workspace."""

from __future__ import annotations

import os
from itertools import islice
from pathlib import Path
from typing import Callable, Iterable, Iterator

from backend.schemas import FileContent, FileNode
from config import PROJECT_ROOT
from tools.file_tools import SECRET_NAMES, SKIP_NAMES, resolve_allowed_path


VISIBLE_SUFFIXES = {
    ".md",
    ".py",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".sh",
    ".toml",
    ".html",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".css",
    ".csv",
}
SKIP_PARTS = (
    SKIP_NAMES | SECRET_NAMES | {"sandboxes", "dist", "build", "llm_config.json"}
)


def visible_name(name: str) -> bool:
    return not name.startswith(".") and name.lower() not in SKIP_PARTS


def linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def visible_files(roots: Iterable[Path]) -> Iterator[Path]:
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir() or linked(root):
            continue
        for parent, dirs, files in os.walk(root):
            directory = Path(parent)
            dirs[:] = sorted(
                d for d in dirs if visible_name(d) and not linked(directory / d)
            )
            for name in sorted(files):
                path = directory / name
                if (
                    visible_name(name)
                    and path.suffix.lower() in VISIBLE_SUFFIXES
                    and path not in seen
                    and not linked(path)
                    and path.is_file()
                ):
                    seen.add(path)
                    yield path


class FileService:
    def __init__(
        self,
        *,
        project_root: Path = PROJECT_ROOT,
        file_roots: list[Path] | None = None,
        run_root_resolver: Callable[[str], list[str | Path]] | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.workspace = self.project_root / "workspace"
        self.samples = self.project_root / "examples" / "sample_outputs"
        self.containers = [
            self.workspace,
            self.project_root / "outputs",
            self.project_root / "generated_product",
        ]
        self.file_roots = (
            file_roots if file_roots is not None else [*self.containers, self.samples]
        )
        self._run_root_resolver = run_root_resolver

    def roots_for_run(self, run_id: str, *, outputs_only: bool = False) -> list[Path]:
        if run_id == "run_mock_reproduce":
            return [self.samples]
        run_root = self.workspace / "runs" / run_id
        if self._run_root_resolver is not None:
            candidates = self._run_root_resolver(run_id)
        else:
            from backend.services.run_service import run_service
            from backend.errors import NotFoundError

            run = run_service.get_run(run_id)
            if run is None:
                raise NotFoundError("Run not found")
            # Keep paths from pre-workspace releases when the run explicitly owns them.
            result = run_service.get_result(run_id) or {}
            metadata = {**result, **run.result_summary}
            candidates = [
                metadata.get(k)
                for k in (
                    "generated_code_output_dir",
                    "reproduce_output_dir",
                    "product_output_dir",
                )
            ]
            if not outputs_only:
                candidates.append(result.get("generated_repo_path"))
                for record in (
                    result,
                    result.get("repository_understanding"),
                    result.get("repo_scan"),
                ):
                    if isinstance(record, dict):
                        candidates.append(record.get("repo_path"))

        roots = []
        for raw in [run_root, *candidates]:
            if not raw:
                continue
            path = self.project_root / raw
            root = path.resolve()
            if path.absolute() != root or not any(
                root != base and root.is_relative_to(base) for base in self.containers
            ):
                continue
            if root.is_relative_to(self.workspace / "runs") and not root.is_relative_to(
                run_root
            ):
                continue
            if root.is_relative_to(self.workspace / "state"):
                continue
            if not any(root.is_relative_to(existing) for existing in roots):
                roots.append(root)
        return roots

    def list_files(
        self, run_id: str = "", limit: int = 200, offset: int = 0
    ) -> list[FileNode]:
        roots = self.roots_for_run(run_id) if run_id else self.file_roots
        nodes = []
        for path in islice(visible_files(roots), offset, offset + limit):
            try:
                size = path.stat().st_size
            except FileNotFoundError:
                continue
            nodes.append(
                FileNode(
                    path=path.relative_to(self.project_root).as_posix(),
                    name=path.name,
                    kind="file",
                    size_bytes=size,
                )
            )
        return nodes

    def visible_path(self, path: str, roots: list[Path]) -> Path:
        candidate = self.project_root / path
        resolved = resolve_allowed_path(candidate, roots)
        if (
            candidate.absolute() != resolved
            or not resolved.is_file()
            or resolved.suffix.lower() not in VISIBLE_SUFFIXES
            or not all(
                visible_name(p) for p in resolved.relative_to(self.project_root).parts
            )
        ):
            raise PermissionError("File unavailable")
        return resolved

    def preview(self, path: str, roots: list[Path], max_chars: int) -> FileContent:
        resolved = self.visible_path(path, roots)
        with resolved.open(encoding="utf-8", errors="replace") as handle:
            content = handle.read(max_chars + 1)
        return FileContent(
            path=resolved.relative_to(self.project_root).as_posix(),
            content=content[:max_chars],
            truncated=len(content) > max_chars,
        )

    def read_content(
        self, path: str, run_id: str = "", max_chars: int = 80_000
    ) -> FileContent:
        roots = self.roots_for_run(run_id) if run_id else self.file_roots
        return self.preview(path, roots, max_chars)


file_service = FileService()
