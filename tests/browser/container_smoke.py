"""Check a reviewed Python command against a real local Docker daemon."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.runtime.docker_runner import DockerRunner


def main() -> None:
    with TemporaryDirectory() as temporary:
        project = Path(temporary)
        (project / "job.py").write_text(
            "from pathlib import Path\n"
            "print(Path('input.txt').read_text())\n"
            "Path('result.txt').write_text('complete')\n",
            encoding="utf-8",
        )
        (project / "input.txt").write_text("sample input", encoding="utf-8")
        result = asyncio.run(
            DockerRunner().run(workspace=project, command=["python", "job.py"])
        )
        assert result.exit_code == 0, result.stderr
        assert result.stdout.strip() == "sample input", result.stdout
        assert not (project / "result.txt").exists()


if __name__ == "__main__":
    main()
