"""Regression checks for the local workbench's file and execution boundaries."""

import asyncio
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from backend.main import app
from backend.schemas import PatchProposeRequest, RunCreateRequest, WorkbenchEvent
from backend.services.event_service import EventService
from backend.services.file_service import FileService
from backend.services.model_settings import resolve_key, save_settings
from backend.services.patch_service import PatchService
from backend.services.run_service import InMemoryRunService
from backend.routers import uploads
from productize.product_scaffold import scaffold_product

client = TestClient(app, base_url="http://localhost")


def test_wrong_run_has_no_artifacts_files_or_checks(tmp_path, monkeypatch):
    from backend.routers import artifacts, files, checks
    from backend.services.artifact_service import ArtifactService

    def roots(run_id):
        return [tmp_path / "workspace" / "runs" / run_id]

    browser = FileService(project_root=tmp_path, run_root_resolver=roots)
    service = ArtifactService()
    service.files = browser
    monkeypatch.setattr(artifacts, "artifact_service", service)
    monkeypatch.setattr(files, "file_service", browser)
    monkeypatch.setattr(checks, "file_service", browser)
    target = roots("sample")[0] / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("sample output")
    path = target.relative_to(tmp_path).as_posix()
    assert client.get("/api/artifacts/empty").json() == []
    assert (
        client.get(f"/api/artifacts/sample/{path}").json()["content"] == "sample output"
    )
    assert client.get(f"/api/artifacts/empty/{path}").status_code == 404
    assert (
        client.get("/api/files/empty/download", params={"path": path}).status_code
        == 404
    )
    assert (
        client.get("/api/files/sample/download", params={"path": path}).content
        == b"sample output"
    )
    assert (
        client.post("/api/checks/empty/syntax", json={"path": str(target)}).status_code
        == 400
    )


def test_file_pages_and_preview(tmp_path):
    root = tmp_path / "workspace" / "demo"
    root.mkdir(parents=True)
    (root / "a.tsx").write_text("abcdefgh")
    (root / "b.ts").write_text("b")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "dependency.js").write_text("c")
    (root / ".env.json").write_text("{}")
    browser = FileService(project_root=tmp_path, file_roots=[root])
    assert [node.name for node in browser.list_files(limit=1, offset=1)] == ["b.ts"]
    assert len(browser.list_files()) == 2
    preview = browser.read_content("workspace/demo/a.tsx", max_chars=3)
    assert preview.truncated and preview.content == "abc"
    with pytest.raises(PermissionError):
        browser.read_content("workspace/demo/.env.json")


def test_pdf_upload_is_atomic_and_uses_portable_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(uploads, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(uploads, "MAX_PDF_BYTES", 12)
    for body, status in [(b"", 400), (b"plain text", 400), (b"%PDF-" + b"x" * 10, 413)]:
        assert (
            client.post(
                "/api/upload/pdf", files={"file": ("paper.pdf", body)}
            ).status_code
            == status
        )
        assert not list(tmp_path.iterdir())
    body = b"%PDF-1.4"
    data = client.post("/api/upload/pdf", files={"file": ("paper.pdf", body)}).json()
    assert data["pdf_path"] == "uploads/" + data["file_id"] + ".pdf"
    assert (tmp_path / Path(data["pdf_path"]).name).read_bytes() == body


def test_untrusted_browser_origin_and_unknown_run_are_rejected():
    assert (
        client.post(
            "/api/runs", headers={"Origin": "https://example.org"}, json={}
        ).status_code
        == 403
    )
    assert client.get("/api/artifacts/missing").status_code == 404


def test_saved_key_stays_bound_to_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.services.model_settings.LLM_CONFIG_FILE", tmp_path / "prefs.json"
    )
    monkeypatch.setenv("LLM_API_KEY", "test-credential")
    monkeypatch.setenv("LLM_BASE_URL", "https://first.invalid/v1")
    save_settings("https://second.invalid/v1", "model", "")
    assert resolve_key("", "https://second.invalid/v1") == ""
    assert resolve_key("••••tial", "https://first.invalid/v1") == "test-credential"
    assert resolve_key("explicit", "https://second.invalid/v1") == "explicit"


def test_patch_restart_and_stale_edit(tmp_path):
    root = tmp_path / "generated"
    root.mkdir()
    target = root / "example.py"
    target.write_text("x = 1")
    options = dict(
        project_root=tmp_path, patch_roots=[root], storage_dir=tmp_path / "patches"
    )
    proposals = PatchService(**options)
    patch = proposals.propose_patch(
        "run", PatchProposeRequest(path="generated/example.py", new_content="x = 2")
    )
    target.write_text("x = 3")
    with pytest.raises(ValueError, match="changed"):
        PatchService(**options).apply_patch(patch.patch_id)
    assert target.read_text() == "x = 3"


def test_scaffold_failure_preserves_existing_product(tmp_path):
    root = tmp_path / "product"
    root.mkdir()
    (root / "README.md").write_text("previous")
    spec = {"generated_files": [{"path": "../invalid", "content": "x"}]}
    with pytest.raises(ValueError):
        scaffold_product(
            "text", "spec", "", "", "", output_dir=root, prototype_plan=spec
        )
    assert (root / "README.md").read_text() == "previous"
    assert list(tmp_path.iterdir()) == [root]


def test_event_stream_replays_multiple_batches_and_releases_subscription(tmp_path):
    service = EventService(tmp_path)
    for number in range(300):
        service.emit(
            WorkbenchEvent(
                event_id=str(number),
                run_id="r",
                node="n",
                agent="a",
                event_type="update",
                status="running",
                message="event",
                created_at="2026-01-01",
            )
        )

    async def replay():
        stream = service.stream("r", after=296)
        assert [(await anext(stream))[0] for _ in range(4)] == [297, 298, 299, 300]
        await stream.aclose()

    asyncio.run(replay())
    assert not service._subscribers


def test_cancelled_worker_cannot_publish_a_success():
    service = InMemoryRunService()
    started, finish = Event(), Event()

    def work(*_args):
        started.set()
        assert finish.wait(10)
        return {"pipeline_status": "complete"}

    with patch.object(service, "_execute_pipeline", side_effect=work):
        run = service.create_run(
            RunCreateRequest(mode="reproduce"), start_pipeline=True
        )
        assert started.wait(10)
        future = service._futures[run.run_id]
        try:
            assert service.cancel_run(run.run_id).status == "cancelled"
            with pytest.raises(ValueError, match="worker"):
                service.retry_run(run.run_id)
        finally:
            finish.set()
        assert future.result(10).status == "cancelled"
    assert service.get_result(run.run_id) is None


def test_deferred_runtime_still_routes_static_failures_to_repair():
    from runtime.routing import route_after_verification

    deferred = {"code": "execution_deferred"}
    for issues, route in [
        ([deferred], "code_review"),
        ([{"code": "syntax_error"}, deferred], "code_repair"),
        (["legacy verification failure"], "code_repair"),
    ]:
        assert (
            route_after_verification({"verification_report": {"issues": issues}})
            == route
        )


def test_interrupted_clone_can_be_retried(tmp_path, monkeypatch):
    from subprocess import CompletedProcess
    from tools.github_tool import clone_github_repo

    attempts = []

    def clone(args, **kwargs):
        checkout = Path(args[-1])
        checkout.mkdir()
        (checkout / ".git").mkdir()
        attempts.append(checkout)
        return CompletedProcess(args, int(len(attempts) == 1), "", "interrupted")

    monkeypatch.setattr("tools.github_tool.subprocess.run", clone)
    url = "https://github.com/example/repository"
    with pytest.raises(RuntimeError, match="interrupted"):
        clone_github_repo(url, tmp_path)
    assert not list(tmp_path.iterdir())
    successful = clone_github_repo(url, tmp_path)
    assert (successful / ".git").is_dir()
    assert clone_github_repo(url, tmp_path) == successful
    assert len(attempts) == 2
