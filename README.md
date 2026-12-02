# CIS Docker Drift

COMP 6700 final project

| Student | Banner ID | Email |
| --- | --- | --- |
| Robbie A. Gafford | 904290964 | rag0062@auburn.edu |

The project extracts security requirements from two CIS Docker PDFs, compares their KDE names and requirements, maps relevant changes to Dockerfile rules, and runs Hadolint. The required model is `google/gemma-3-1b-it`.

## Setup

Use Python 3.12 and Hadolint 2.14.0. Create and activate a virtual environment, then run:

```text
python -m pip install -r requirements.txt
hf auth login
python install.py
```

Accept the Gemma model terms on Hugging Face before downloading the checkpoint. `install.py` runs the tests, enables the repository hooks, and builds a native PyInstaller executable. The Windows executable is included. GitHub Actions builds the Linux executable and saves it as an artifact.

## Run

```text
python main.py docker-cis-v0.pdf docker-cis-v1.pdf dockerfiles.zip --output results
```

Use `--hadolint PATH` when Hadolint is outside PATH. The executable accepts the same inputs. Activate the environment first, or pass `--python PATH_TO_VENV_PYTHON` as its first argument.

The supported grading pairs are v0/v1, v0/v2, v1/v2, v1/v1, and v2/v2. Use separate result directories to preserve each run. The Dockerfile dataset stays outside the repository.

The pipeline writes two document-named KDE YAML files, a prompt/output log, two comparison reports, the mapped Hadolint rule report, and a CSV with `FilePath`, `DefaultSeverity`, `RULEID`, and `COUNT`. PROMPT.md contains the three prompt templates.

## Tests

```text
python -B -m unittest discover -v
```

There are 13 test cases for the required six extractor, three comparator, and four executor functions. CI also exercises real Hadolint and retains the execution log. Model responses in unit tests are fixtures.

GitHub Actions runs on pushes, pull requests, and manual requests. GitHub provides no local `git pull` event. The post-merge and post-rewrite hooks run local tests after merges and rebases. On Linux, enable their execute permission with `chmod +x .githooks/*`. An already-up-to-date pull requires running the test command manually.

## Verification status

All 13 tests passed locally and in GitHub Actions. The Windows binary was built and its entry point checked in a virtual environment. The Linux binary is built by CI.

The official Gemma checkpoint and course Dockerfile ZIP are available locally. Actual extraction and full-dataset scanning are in progress. Generated artifacts are added after successful completion and validation.

The extractor runs all three prompt types on bounded excerpts. It accepts source-supported requirement strings from Gemma, normalizes shared names across versions, and retains the complete PDF description and remediation for model-identified controls. This preserves requirement changes within an unchanged control title. The raw log records the exact prompts and model replies.

Hadolint scans batches concurrently and preserves original ZIP paths. If a malformed file crashes Hadolint, the batch is retried one file at a time. Tool failures are recorded in a separate `.errors.txt` report beside the CSV; they are not counted as lint violations. The optional scan cache is keyed by the archive hash, tool version, selected rules, and registry configuration.
