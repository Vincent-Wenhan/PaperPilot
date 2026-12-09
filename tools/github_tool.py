"""Validation and shallow cloning helpers for public GitHub repositories."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse


_REPO_PART_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


def _parse_github_repo(url: str) -> tuple[str, str] | None:
    try:
        parsed = urlparse(url.strip())
        if parsed.port not in {None, 443 if parsed.scheme == "https" else 80}:
            return None
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.hostname not in {"github.com", "www.github.com"}:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None

    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if len(parts) != 2:
        return None
    owner, repo = parts
    if repo.endswith(".git"):
        repo = repo[:-4]
    if owner in {"", ".", ".."} or repo in {"", ".", ".."}:
        return None
    if not _REPO_PART_PATTERN.fullmatch(owner):
        return None
    if not _REPO_PART_PATTERN.fullmatch(repo):
        return None
    return owner, repo


def is_valid_github_url(url: str) -> bool:
    """Return whether ``url`` identifies a GitHub owner/repository pair."""
    return _parse_github_repo(url) is not None


def clone_github_repo(
    github_url: str,
    workspace_dir: str | Path = "workspace",
) -> Path:
    """Clone a GitHub repository with depth one and return its local path."""
    repo_parts = _parse_github_repo(github_url)
    if repo_parts is None:
        raise ValueError(
            "Invalid GitHub URL. Only https://github.com/owner/repo is supported."
        )

    owner, repo = repo_parts
    workspace = Path(workspace_dir).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    repo_path = workspace / f"{owner}__{repo}"

    def cached_checkout() -> bool:
        if repo_path.is_symlink() or repo_path.is_junction():
            raise ValueError("The repository cache must be a local directory.")
        if not repo_path.exists():
            return False
        if not (repo_path / ".git").is_dir():
            raise FileExistsError(f"Repository cache is incomplete: {repo_path}")
        return True

    if cached_checkout():
        return repo_path

    with TemporaryDirectory(dir=workspace, prefix=".paperpilot-clone-") as temporary:
        checkout = Path(temporary) / "checkout"
        try:
            result = subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--",
                    f"https://github.com/{owner}/{repo}.git",
                    str(checkout),
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
                env={
                    **os.environ,
                    "GIT_TERMINAL_PROMPT": "0",
                    "GCM_INTERACTIVE": "Never",
                },
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("GitHub clone timed out.") from exc
        except OSError as exc:
            raise RuntimeError(f"Unable to start git clone: {exc}") from exc
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"GitHub clone failed: {detail}")
        try:
            checkout.rename(repo_path)
        except OSError:
            # A concurrent caller may already have published its complete clone.
            if not cached_checkout():
                raise
    return repo_path
