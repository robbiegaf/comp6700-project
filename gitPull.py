"""Run project tests after every pull in the project's virtual environment."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def install_proxy(project):
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("Activate a Python virtual environment before running install.py")
    scripts = Path(sys.executable).parent
    config = scripts / "cisGit.json"
    if config.exists():
        git = json.loads(config.read_text(encoding="utf-8"))["git"]
    else:
        search = os.pathsep.join(
            part for part in os.get_exec_path()
            if Path(part).resolve() != scripts.resolve()
        )
        git = shutil.which("git", path=search)
    if not git or not Path(git).is_file():
        raise RuntimeError("Install Git before installing the pull test launcher")
    config.write_text(json.dumps({"git": git}), encoding="utf-8")
    arguments = [sys.executable, str(Path(project) / "gitPull.py"),
                 "--real-git", git, "--project", str(project), "--"]
    if os.name == "nt":
        proxy = scripts / "git.cmd"
        proxy.write_text("@echo off\n" + subprocess.list2cmdline(arguments) + " %*\nexit /b %errorlevel%\n", encoding="utf-8")
    else:
        proxy = scripts / "git"
        proxy.write_text("#!/bin/sh\nexec " + shlex.join(arguments) + ' "$@"\n', encoding="utf-8")
        proxy.chmod(0o755)
    return git


def is_pull(arguments):
    values = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value in values:
            index += 2
        elif value.startswith("-"):
            index += 1
        else:
            return value == "pull"
    return False


def main(arguments=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--real-git", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    options = parser.parse_args(arguments)
    forwarded = options.arguments
    if forwarded[:1] == ["--"]:
        forwarded = forwarded[1:]
    environment = os.environ.copy()
    environment["CIS_PULL_WRAPPER"] = "1"
    result = subprocess.run([options.real_git, *forwarded], env=environment, check=False)
    if is_pull(forwarded):
        tests = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-v"],
                               cwd=options.project, check=False)
        return result.returncode or tests.returncode
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
