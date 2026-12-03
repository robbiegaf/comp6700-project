"""Test the project, enable repository hooks, and build its PyInstaller binary."""

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from gitPull import install_proxy


def main():
    project = Path(__file__).resolve().parent
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("Activate a Python virtual environment before running install.py")
    subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-v"],
        cwd=project, check=True,
    )
    git = install_proxy(project)
    if git:
        repository = subprocess.run(
            [git, "rev-parse", "--show-toplevel"], cwd=project,
            capture_output=True, text=True, check=False,
        )
        if repository.returncode == 0 and Path(repository.stdout.strip()).resolve() == project:
            for hook in (project / ".githooks").iterdir():
                hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            subprocess.run(
                [git, "config", "--local", "core.hooksPath", ".githooks"],
                cwd=project, check=True,
            )

    with tempfile.TemporaryDirectory(prefix="cis-docker-build-") as work:
        command = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
            "--name", "cisDockerDrift", "--distpath", str(project),
            "--workpath", str(Path(work) / "build"), "--specpath", work,
        ]
        for filename in ("main.py", "extractor.py", "comparator.py", "executor.py", "PROMPT.md"):
            command.extend(["--add-data", f"{project / filename}{os.pathsep}."])
        subprocess.run([*command, str(project / "launcher.py")], cwd=project, check=True)

    executable = project / ("cisDockerDrift.exe" if os.name == "nt" else "cisDockerDrift")
    subprocess.run([str(executable), "--python", sys.executable, "--help"], cwd=project, check=True)
    print(f"Built and checked {executable}")


if __name__ == "__main__":
    main()
