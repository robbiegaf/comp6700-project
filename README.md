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

Accept the Gemma model terms on Hugging Face before downloading the checkpoint. `install.py` runs the tests, installs the virtual environment's Git launcher, enables repository hooks when installed in a clone, and builds a native PyInstaller executable. The Windows executable is included. GitHub Actions builds the Linux executable and saves it as an artifact.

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

There are 13 test cases for the required six extractor, three comparator, and four executor functions, plus one integration test for automatic pull tests. CI also exercises real Hadolint and retains the execution log. Model responses in unit tests are fixtures.

GitHub Actions runs on pushes, pull requests, and manual requests. GitHub's [supported workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) do not include local `git pull`. After `python install.py`, keep the virtual environment activated and use ordinary `git pull`: its Git launcher delegates to the original Git executable, then runs all project tests even for an already-up-to-date or failed pull. Other Git commands pass through. The launcher changes only that virtual environment; it does not change global Git settings or credentials. Repository hooks also run tests on merges and rebases outside the launcher. The assignment's literal GitHub Actions-on-local-pull wording needs instructor clarification because that remote event does not exist.

## Verification status

All 14 tests passed locally. GitHub Actions publishes the current execution log. The Windows binary was built and its entry point checked in a virtual environment. The Linux binary is built by CI.

Actual Gemma extraction and all five comparison cases are complete. The YAML files cover all 117 control titles in v0, 117 in v1, and 118 in v2. The course archive scan completed all 397,567 Dockerfiles and recorded 2,230,719 findings in 1,560,192 grouped rows, with no remaining tool failures.

`outputs/task1` contains the three document YAML files, `llmOutput.txt`, and `modelErrors.txt`. The latter records malformed responses discarded during extraction. Each pair directory contains its element name, requirement, and mapped rule reports. All three cross-version pairs produced `NO MAPPING FOUND`; both identical-document pairs produced `NO DIFFERENCES FOUND`. They share the same scan with all rules enabled.

Download the [full CSV](https://github.com/robbiegaf/comp6700-project/releases/download/finalSubmission/hadolintResults.zip) and extract it into `outputs`. The CSV uses the four required columns. The Windows binary is `cisDockerDrift.exe`. [GitHub Actions](https://github.com/robbiegaf/comp6700-project/actions/workflows/tests.yml) provides the test log and Linux binary.

The [complete project package](https://github.com/robbiegaf/comp6700-project/releases/download/finalSubmission/cisDockerDriftProject.zip) includes the source, tests, Windows executable, and all outputs, including the full CSV.

The extractor runs all three prompt types on bounded excerpts, then repeats them on individual controls that were missed. A final focused zero-shot pass requests any remaining titles verbatim. It accepts requirement strings supported by the source. Titles with the same content words are linked to their source spelling, preserving numbers and path identifiers. For identified controls, KDE names come from the source title and requirements retain the complete title, description, and remediation. This preserves requirement changes within an unchanged title. The raw log records the exact prompts and model replies.

Extraction started on CPU with PyTorch 2.8.0 and continued on an RTX 4050 using PyTorch 2.6.0 with CUDA 12.4 and float16 weights. Cached responses retain their original text. The pinned requirements reflect the final runtime.

Response parsing merges sequential JSON objects and repeated keys, accepts title arrays, and balances missing brackets without adding requirement text. An unusable response is logged in `modelErrors.txt`; the other prompt strategies continue. Extraction fails if no source-supported requirements are found.

Hadolint scans batches concurrently and preserves original ZIP paths. If a malformed file crashes Hadolint, the batch is retried one file at a time. Tool failures are recorded in a separate `.errors.txt` report beside the CSV; they are not counted as lint violations. The optional scan cache is keyed by the archive hash, tool version, selected rules, and registry configuration.

Hadolint 2.14.0's [DL3000 implementation](https://github.com/hadolint/hadolint/blob/v2.14.0/src/Hadolint/Rule/DL3000.hs) crashes when checking a one-letter relative `WORKDIR`. The two affected archive members are `dokcerfiles/278746914.Dockerfile` and `dokcerfiles/5ebbc604b27076c59dd0a03f37d186921de5fa60.Dockerfile`. Only after detecting this specific crash, the scanner retries a temporary copy with `WORKDIR K` written as the equivalent relative path `WORKDIR ./K`. Both returned actual lint results, including DL3000 for the relative path. The archive is unchanged. Retries are reported on the console and in DataFrame attributes. Tests compare the retry's findings against the equivalent explicit path and verify the original archive bytes.
