# CIS Docker Drift

COMP 6700 solo final project

| Student | Banner ID | Auburn email |
| --- | --- | --- |
| Robbie A. Gafford | 904290964 | rag0062@auburn.edu |

The program compares security requirements in two CIS Docker benchmark PDF versions and uses their differences to select Hadolint rules. The extractor uses Google Gemma 3 1B Instruct (`google/gemma-3-1b-it`).

## Setup

Use 64-bit Python 3.12 and install [Hadolint 2.14.0](https://github.com/hadolint/hadolint/releases/tag/v2.14.0). Put its executable on your PATH or pass its full path with `--hadolint`.

Create and activate a virtual environment, then install the dependencies.

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python install.py
~~~

On Linux, activate the environment with `source .venv/bin/activate`.

Sign in to [Hugging Face](https://huggingface.co/google/gemma-3-1b-it) and accept the Gemma terms for your account. Use `hf auth login` in the virtual environment or pass a local copy of the checkpoint with `--model`.

## Run

~~~text
python main.py PATH_TO_OLD_PDF PATH_TO_NEW_PDF PATH_TO_DOCKERFILES_ZIP --output results
~~~

From PowerShell, use `.\cis-docker-drift.exe` in place of `python main.py` to run the Windows executable with the active virtual environment. You can also pass `--python PATH_TO_VENV_PYTHON` as the first argument to either executable. The Linux build is available from a successful GitHub Actions run and can be launched with `./cis-docker-drift` after setting its execute permission with `chmod +x`.

Use a different output directory for each pairing if keeping multiple runs. The five grading pairs are v0/v1, v0/v2, v1/v2, v1/v1, and v2/v2. The third argument is the Dockerfile ZIP for every pair.

Each run writes two document-named KDE YAML files, `llm-output.txt`, `element-names.txt`, `element-requirements.txt`, `hadolint-rules.txt`, and `hadolint-results.csv`. The CSV has `FilePath`, `DefaultSeverity`, `RULEID`, and `COUNT`.

The extractor takes control titles, descriptions, and remediation sections from CIS PDFs when their layout includes a profile applicability field. This preserves requirements that change while their title stays the same. For other text PDFs it uses the available text. Gemma processes complete control blocks with the zero-shot, few-shot, and chain-of-thought templates in PROMPT.md. The extractor keeps source-supported requirements and resolves competing element names by the number of prompts that proposed them. It shares the chosen name for an identical requirement across both documents. Repeated identical document text reuses the generated extraction and produces a separate YAML file for each input. Invalid model JSON stops extraction and saves the raw responses for diagnosis.

Hadolint 2.14.0 runs in JSON mode with an explicit configuration. When differences map to rules, the configuration ignores all other rules. Both fallback messages enable all rules, including the two checks with a default severity of `ignore`. The CSV retains their default severity. Inherited Hadolint environment overrides and inline ignore pragmas cannot suppress these scans. Requirement comparisons preserve case because paths, usernames, and Dockerfile arguments can be case sensitive.

Mappings use rules implemented in Hadolint 2.14.0. The container user, unnecessary package, HEALTHCHECK, and COPY/ADD controls map to DL3002, DL3015, DL3057, and DL3020 respectively. These provide the checks defined by Hadolint for those subjects. Explicit image tag, package version, destination path, and registry requirements also have mappings. DL3026 requires an explicit registry allowlist supplied with `--trusted-registry`. Broader controls such as image signature validation and detecting arbitrary secrets have no direct rule in this pinned release and produce `NO MAPPING FOUND` when no other control maps.

## Tests and packaging

~~~text
python -B -m unittest discover -v
~~~

The 13 test cases cover the six extractor functions, three comparator functions, and four executor functions. They use temporary input files and fixture responses for Gemma. Set `HADOLINT_EXECUTABLE` to the Hadolint binary to include real command-line scans in the executor test. GitHub Actions installs the pinned Hadolint release, runs all 13 tests, attaches the test log, and builds and checks a Linux executable. Its test environment installs only the dependencies needed for testing and packaging.

GitHub Actions has no event for a local `git pull`. The workflow runs on pushes, pull requests, and manual requests. The versioned hooks run tests locally after a pull that merges or rebases commits. `python install.py` runs tests, enables these hooks when the project directory is the repository root, and builds and checks a native executable. You can also enable the hooks manually for your clone.

~~~text
git config core.hooksPath .githooks
~~~

On Linux, also run `chmod +x .githooks/post-merge .githooks/post-rewrite`. A pull that reports it is already up to date has no merge or rebase hook. Run `python -B -m unittest discover -v` after that pull to execute the tests. The GitHub event and local hook behavior follow the [GitHub Actions event reference](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) and the [Git hook reference](https://git-scm.com/docs/githooks).

To rebuild the executable for your OS, run this command from the project directory with the virtual environment active.

~~~text
python -m PyInstaller --onefile --name cis-docker-drift --add-data "main.py:." --add-data "extractor.py:." --add-data "comparator.py:." --add-data "executor.py:." --add-data "PROMPT.md:." launcher.py
~~~

The executable is created in `dist`. It runs the bundled pipeline using the activated virtual environment's Python and installed dependencies.

