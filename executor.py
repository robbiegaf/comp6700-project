"""Map Dockerfile controls and aggregate Hadolint JSON diagnostics."""

import csv
import io
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from zipfile import ZipFile

import pandas as pd
import yaml

from comparator import NO_NAMES, NO_REQUIREMENTS

NO_DIFFERENCES = "NO DIFFERENCES FOUND"
NO_MAPPING = "NO MAPPING FOUND"
COLUMNS = ["FilePath", "DefaultSeverity", "RULEID", "COUNT"]
HADOLINT_VERSION = "2.14.0"
# Implemented DL rules in the pinned release. ShellCheck uses SC1000-SC9999.
# https://github.com/hadolint/hadolint/tree/v2.14.0/src/Hadolint/Rule
HADOLINT_RULES = set("""
DL1001 DL3000 DL3001 DL3002 DL3003 DL3004 DL3006 DL3007 DL3008 DL3009
DL3010 DL3011 DL3012 DL3013 DL3014 DL3015 DL3016 DL3018 DL3019 DL3020
DL3021 DL3022 DL3023 DL3024 DL3025 DL3026 DL3027 DL3028 DL3029 DL3030
DL3032 DL3033 DL3034 DL3035 DL3036 DL3037 DL3038 DL3040 DL3041 DL3042
DL3043 DL3044 DL3045 DL3046 DL3047 DL3048 DL3049 DL3050 DL3051 DL3052
DL3053 DL3054 DL3055 DL3056 DL3057 DL3058 DL3059 DL3060 DL3061 DL3062
DL4000 DL4001 DL4003 DL4004 DL4005 DL4006
""".split())
DEFAULT_IGNORED = {"DL1001", "DL3057"}

# Match Dockerfile build controls with a direct or partial Hadolint check.
CONTROL_RULES = {
    "DL3002": r"\buser for (?:the )?container\b|\b(?:non[- ]root|unprivileged)\b.*\b(?:container|dockerfile)\b|\b(?:container|dockerfile)\b.*\b(?:non[- ]root|unprivileged)\b",
    "DL3006": r"\b(?:explicit|pinned|fixed) (?:base )?image tag\b",
    "DL3007": r"\blatest tag\b",
    "DL3008": r"\bpin\w*\b.*\bapt-get\b",
    "DL3015": r"\bunnecessary packages\b|\bno-install-recommends\b",
    "DL3018": r"\bpin\w*\b.*\bapk\b",
    "DL3057": r"\bhealthcheck\b|\bhealth check\b",
    "DL3020": r"\bcopy\b.{0,45}\badd\b|\badd\b.{0,45}\bcopy\b",
    "DL3026": r"\b(?:trusted|approved|allowed) (?:base image |image )?registr(?:y|ies)\b",
    "DL3045": r"\bcopy\b.{0,50}\b(?:absolute|workdir)\b",
}


def load_differences(names_path, requirements_path):
    names_text = Path(names_path).read_text(encoding="utf-8").strip()
    names = [] if names_text == NO_NAMES else names_text.splitlines()
    with open(requirements_path, encoding="utf-8", newline="") as stream:
        text = stream.read().strip()
    requirements = [] if text == NO_REQUIREMENTS else list(csv.reader(io.StringIO(text)))
    if not names_text or not text or any(len(row) != 2 or not all(row) for row in requirements):
        raise ValueError("Invalid comparator reports")
    return names, requirements


def map_rules(differences, output):
    names, requirements = differences
    subjects = names + [" ".join(row) for row in requirements]
    rules = [
        rule for rule, pattern in sorted(CONTROL_RULES.items())
        if any(re.search(pattern, subject, re.I) for subject in subjects)
    ]
    lines = rules or [NO_MAPPING if subjects else NO_DIFFERENCES]
    Path(output).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def run_hadolint(report, archive, executable="hadolint", trusted_registries=()):
    lines = Path(report).read_text(encoding="utf-8").splitlines()
    if lines in ([NO_MAPPING], [NO_DIFFERENCES]):
        selection = None
    elif lines and all(
        line in HADOLINT_RULES or re.fullmatch(r"SC[1-9]\d{3}", line) for line in lines
    ):
        selection = set(lines)
    else:
        raise ValueError("Invalid Hadolint rule report")
    if selection is not None and "DL3026" in selection and not trusted_registries:
        raise ValueError("DL3026 needs at least one approved --trusted-registry")
    # Inherited Hadolint overrides would change selection and default severities.
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("HADOLINT_")}
    version = subprocess.run(
        [executable, "--version"], capture_output=True, text=True,
        encoding="utf-8", check=False, env=environment,
    )
    if version.returncode or version.stdout.strip().split()[-1:] != [HADOLINT_VERSION]:
        raise ValueError(f"Hadolint {HADOLINT_VERSION} is required")
    command = [executable, "--format", "json", "--no-fail", "--disable-ignore-pragma"]
    enabled_ignored = DEFAULT_IGNORED if selection is None else DEFAULT_IGNORED & selection
    for rule in sorted(enabled_ignored):
        command.extend(["--info", rule])
    for registry in trusted_registries:
        command.extend(["--trusted-registry", registry])

    records = []
    with ZipFile(archive) as dataset, tempfile.TemporaryDirectory() as work:
        # Use a controlled filename and preserve the original ZIP path in the report.
        dockerfile = Path(work) / "Dockerfile"
        config = Path(work) / "hadolint.yaml"
        configuration = {}
        if selection is not None:
            # Hadolint offers an ignore list rather than a rule allowlist.
            available = HADOLINT_RULES | {f"SC{number}" for number in range(1000, 10000)}
            configuration["ignored"] = sorted(available - selection)
        config.write_text(yaml.safe_dump(configuration), encoding="utf-8")
        command.extend(["--config", str(config)])
        members = [
            member for member in dataset.infolist()
            if not member.is_dir()
            and not any(part.startswith((".", "~")) or part == "__MACOSX" for part in PurePosixPath(member.filename).parts)
            and PurePosixPath(member.filename).name.casefold() not in {"readme", "readme.md", "license", "license.txt"}
        ]
        if not members:
            raise ValueError("The Dockerfile ZIP contains no usable files")
        for member in members:
            with dataset.open(member) as source, dockerfile.open("wb") as target:
                copyfileobj(source, target)
            completed = subprocess.run(
                [*command, str(dockerfile)], cwd=work,
                capture_output=True, text=True, encoding="utf-8", check=False, env=environment,
            )
            if completed.returncode:
                raise RuntimeError(f"Hadolint failed on {member.filename}: {completed.stderr.strip()}")
            for finding in json.loads(completed.stdout):
                if selection is None or finding["code"] in selection or finding["code"] == "DL1000":
                    # DL1000 is a parse failure, so selected rules cannot be evaluated.
                    if finding["code"] == "DL1000" and selection is not None:
                        raise ValueError(f"Cannot parse {member.filename}: {finding['message']}")
                    default_level = "ignore" if finding["code"] in DEFAULT_IGNORED else finding["level"]
                    records.append((member.filename, default_level, finding["code"]))

    frame = pd.DataFrame(records, columns=COLUMNS[:3])
    return frame.groupby(COLUMNS[:3], sort=True).size().reset_index(name="COUNT")


def write_scan_csv(frame, output):
    frame.to_csv(output, columns=COLUMNS, index=False)
    return output

