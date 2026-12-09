"""Patch-first editing helpers for generated code and products."""

from __future__ import annotations

import difflib
import os
from threading import RLock
import tempfile
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from backend.services.event_service import STORAGE_DIR
from backend.schemas import PatchApplyResult, PatchProposal, PatchProposeRequest
from config import PROJECT_ROOT
from backend.services.file_service import file_service, visible_name
from tools.file_tools import resolve_allowed_path


class PatchService:
    """Generate and apply reviewed patches inside generated-code roots only.

    Patch lifecycle:
      propose → PendingAction → approve → apply → syntax_check → event
    """

    def __init__(
        self,
        *,
        project_root: Path = PROJECT_ROOT,
        patch_roots: list[Path] | None = None,
        storage_dir: Path | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.patch_roots = patch_roots
        self._lock = RLock()
        self._patches: dict[str, PatchProposal] = {}
        self._storage_dir = storage_dir
        if storage_dir is not None:
            for path in storage_dir.glob("patch_*.json"):
                patch = PatchProposal.model_validate_json(path.read_bytes())
                self._patches[patch.patch_id] = patch

    def _save(self, patch: PatchProposal) -> None:
        with self._lock:
            if self._storage_dir is not None:
                self._storage_dir.mkdir(parents=True, exist_ok=True)
                path = self._storage_dir / f"{patch.patch_id}.json"
                temporary = path.with_suffix(".tmp")
                try:
                    temporary.write_text(patch.model_dump_json(), encoding="utf-8")
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            self._patches[patch.patch_id] = patch

    def _target(self, run_id: str, path: str) -> Path:
        if self.patch_roots is None and run_id == "run_mock_reproduce":
            raise PermissionError("Sample files are read-only.")
        roots = self.patch_roots
        if roots is None:
            roots = file_service.roots_for_run(run_id, outputs_only=True)
        target = self.project_root / path
        resolved = resolve_allowed_path(target, roots, allow_missing=True)
        if target.absolute() != resolved or not all(
            visible_name(p) for p in resolved.relative_to(self.project_root).parts
        ):
            raise PermissionError("Patch target unavailable.")
        return resolved

    def list_patches(self, run_id: str = "") -> list[PatchProposal]:
        with self._lock:
            matches = [
                p for p in self._patches.values() if not run_id or p.run_id == run_id
            ]
            return [deepcopy(p) for p in matches]

    def propose_patch(
        self,
        run_id: str,
        request: PatchProposeRequest,
    ) -> PatchProposal:
        resolved = self._target(run_id, request.path)
        old_content = ""
        if resolved.exists():
            if not resolved.is_file():
                raise ValueError(f"Patch target is not a file: {resolved}")
            with resolved.open(encoding="utf-8") as original:
                old_content = original.read(600_001)
            if len(old_content) > 600_000:
                raise ValueError("Patch target exceeds the 600,000 character limit.")
        diff = "".join(
            difflib.unified_diff(
                old_content.splitlines(keepends=True),
                request.new_content.splitlines(keepends=True),
                fromfile=f"a/{request.path}",
                tofile=f"b/{request.path}",
            )
        )
        patch = PatchProposal(
            patch_id=f"patch_{uuid4().hex[:12]}",
            run_id=run_id,
            path=resolved.relative_to(self.project_root).as_posix(),
            old_content=old_content,
            new_content=request.new_content,
            unified_diff=diff,
            reason=request.reason,
        )
        self._save(patch)
        return deepcopy(patch)

    def apply_patch(self, patch_id: str) -> PatchApplyResult | None:
        with self._lock:
            return self._apply_locked(patch_id)

    def _apply_locked(self, patch_id: str) -> PatchApplyResult | None:
        patch = self._patches.get(patch_id)
        if patch is None:
            return None
        resolved = self._target(patch.run_id, patch.path)
        current = resolved.read_text(encoding="utf-8") if resolved.exists() else ""
        if current != patch.old_content or patch.status != "proposed":
            raise ValueError(
                "File or proposal changed. Review a new diff before applying."
            )
        resolved.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file first, run syntax check, then atomic rename.
        fd, temp_name = tempfile.mkstemp(
            dir=resolved.parent,
            prefix=".patch-",
            suffix=resolved.suffix or ".tmp",
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(patch.new_content)
                handle.flush()
                os.fsync(handle.fileno())

            check_ok, check_msg = self._syntax_check(temp_path)
            if not check_ok:
                # Syntax failed: do not touch the target file.
                updated = patch.model_copy(update={"status": "rejected"})
                self._save(updated)
                return PatchApplyResult(
                    patch_id=patch_id,
                    path=patch.path,
                    applied=False,
                    message=f"Patch rejected: syntax check failed: {check_msg}",
                    syntax_ok=False,
                    syntax_failures=[{"path": patch.path, "error": check_msg}],
                )

            # Atomic replace.
            os.replace(temp_path, resolved)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

        updated = patch.model_copy(update={"status": "applied"})
        self._save(updated)
        return PatchApplyResult(
            patch_id=patch_id,
            path=patch.path,
            applied=True,
            message="Patch applied to generated workspace file.",
            syntax_ok=True,
            syntax_failures=[],
        )

    def get_patch(self, patch_id: str) -> PatchProposal | None:
        patch = self._patches.get(patch_id)
        return deepcopy(patch) if patch else None

    def _syntax_check(self, resolved: Path) -> tuple[bool, str]:
        if resolved.suffix != ".py":
            return True, ""
        try:
            compile(resolved.read_bytes(), str(resolved), "exec")
            return True, ""
        except (OSError, SyntaxError) as exc:
            return False, f"{type(exc).__name__}: {exc}"


patch_service = PatchService(storage_dir=STORAGE_DIR / "patches")
