"""Launch the bundled pipeline with the active virtual environment."""

import os
import subprocess
import sys
from pathlib import Path


def main():
    arguments = sys.argv[1:]
    if arguments[:1] == ["--python"]:
        if len(arguments) < 2:
            raise SystemExit("--python requires the virtual environment's Python executable.")
        python = Path(arguments[1])
        arguments = arguments[2:]
    else:
        active_venv = os.environ.get("VIRTUAL_ENV")
        if not active_venv:
            raise SystemExit("Activate the virtual environment or pass --python PATH before the inputs.")
        python_name = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        python = Path(active_venv) / python_name

    if not python.is_file():
        raise SystemExit(f"Virtual environment Python was not found: {python}")

    environment = os.environ.copy()
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            from ctypes import windll

            windll.kernel32.SetDllDirectoryW(None)
        elif "LD_LIBRARY_PATH_ORIG" in environment:
            environment["LD_LIBRARY_PATH"] = environment.pop("LD_LIBRARY_PATH_ORIG")
        else:
            environment.pop("LD_LIBRARY_PATH", None)

    pipeline = Path(__file__).with_name("main.py")
    return subprocess.call([str(python), str(pipeline), *arguments], env=environment)


if __name__ == "__main__":
    raise SystemExit(main())

