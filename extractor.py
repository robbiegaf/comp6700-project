"""Extract and record security requirements with Gemma 3."""

import json
import re
from pathlib import Path

import yaml
from pypdf import PdfReader

MODEL = "google/gemma-3-1b-it"
PROMPTS = Path(__file__).with_name("PROMPT.md")
PROMPT_PATTERN = re.compile(r"^## ([\w-]+)\s+~~~text\n(.*?)\n~~~", re.M | re.S)


def validate_documents(first, second):
    """Return paths and extractable text from two valid PDFs."""
    documents, text_cache = [], {}
    for filename in (first, second):
        path = Path(filename).resolve()
        if path.suffix.lower() != ".pdf" or not path.is_file():
            raise ValueError(f"Expected an existing PDF: {path}")
        if path in text_cache:
            documents.append((path, text_cache[path]))
            continue
        try:
            with path.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("missing PDF header")
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise ValueError("encrypted PDF")
            pages = [page.extract_text(extraction_mode="layout") or "" for page in reader.pages]
            plain_pages = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:
            raise ValueError(f"Cannot read {path}: {exc}") from exc
        controls = []
        for page_number, page in enumerate(pages):
            before_profile, marker, _ = page.partition("Profile Applicability:")
            heading = " ".join(before_profile.split())
            if marker and re.match(r"^\d+(?:\.\d+)+\s+", heading):
                # Titles alone miss requirement changes inside a control.
                control_number = heading.split()[0]
                plain_heading = plain_pages[page_number].partition("Profile Applicability:")[0]
                position = plain_heading.find(control_number)
                if position >= 0:
                    heading = " ".join(plain_heading[position:].split())
                heading = re.sub(r"^\d+(?:\.\d+)+\s+", "", heading)
                heading = re.sub(r"\s+\((?:Automated|Manual|Scored|Not Scored)\)$", "", heading)
                controls.append((page_number, heading))
        requirements = []
        for index, (start_page, heading) in enumerate(controls):
            end_page = controls[index + 1][0] if index + 1 < len(controls) else len(pages)
            # Plain extraction preserves words split across font spans in v2.
            section = "\n".join(plain_pages[start_page:end_page])
            section = re.sub(r"(?m)^\s*Page\s+\d+[^\n]*$", "", section)
            parts = [heading]
            for label in ("Description", "Remediation"):
                match = re.search(
                    rf"(?s)\b{label}:\s*(.*?)(?=\b(?:Rationale|Impact|Audit|"
                    r"Remediation|Default Value|References|CIS Controls|CIS Critical Security Controls):|\Z)",
                    section,
                )
                if match:
                    parts.append(f"{label}: " + " ".join(match.group(1).split()))
            requirements.append("\n".join(parts))
        cleaned = [
            line.strip()
            for page in pages
            for line in page.splitlines()
            if not re.search(r"\.{4,}\s*\d+\s*$", line)
        ]
        content = "\n\n".join(requirements).strip() if controls else "\n".join(cleaned).strip()
        if not content:
            raise ValueError(f"No extractable text in {path}")
        text_cache[path] = content
        documents.append((path, content))
    return documents


def _prompt(kind, excerpt):
    templates = dict(PROMPT_PATTERN.findall(PROMPTS.read_text(encoding="utf-8-sig")))
    return templates[kind].replace("{excerpt}", excerpt)


def zero_shot(excerpt):
    return _prompt("zero-shot", excerpt)


def few_shot(excerpt):
    return _prompt("few-shot", excerpt)


def chain_of_thought(excerpt):
    return _prompt("chain-of-thought", excerpt)


def _excerpts(content):
    # Keep a control and its requirements together instead of cutting sentences.
    chunk, word_count = [], 0
    for paragraph in re.split(r"\n\s*\n", content):
        words = len(paragraph.split())
        if chunk and word_count + words > 250:
            yield "\n\n".join(chunk)
            chunk, word_count = [], 0
        chunk.append(paragraph)
        word_count += words
    if chunk:
        yield "\n\n".join(chunk)


def _normal(value):
    return " ".join(value.split())


def extract_kdes(documents, generate, destination):
    """Run every prompt and write one YAML artifact per input."""
    records, paths, cache, originals, all_votes, body_parents = [], [], {}, {}, {}, {}
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for index, (path, content) in enumerate(documents, start=1):
        if content not in cache:
            candidates = set()
            for number, excerpt in enumerate(_excerpts(content), start=1):
                for kind, builder in (
                    ("zero-shot", zero_shot), ("few-shot", few_shot),
                    ("chain-of-thought", chain_of_thought),
                ):
                    prompt = builder(excerpt)
                    try:
                        reply = generate(prompt)
                    except Exception:
                        write_model_log(records, destination / "llm-output.txt")
                        raise
                    records.append((f"{path.name} / excerpt {number}", kind, prompt, reply))
                    try:
                        response = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", reply))
                    except (json.JSONDecodeError, TypeError) as exc:
                        write_model_log(records, destination / "llm-output.txt")
                        raise ValueError(f"Invalid Gemma JSON for {path.name}, {kind}, excerpt {number}") from exc
                    if not isinstance(response, dict):
                        if isinstance(response, list) and all(isinstance(value, str) for value in response):
                            response = {re.sub(r"^Ensure\s+(?:that\s+)?", "", value): [value] for value in response}
                        else:
                            write_model_log(records, destination / "llm-output.txt")
                            raise ValueError(f"Expected Gemma controls for {path.name}, {kind}, excerpt {number}")
                    for name, requirements in response.items():
                        if not name.strip() or not isinstance(requirements, list):
                            continue
                        for requirement in requirements:
                            if not isinstance(requirement, str):
                                continue
                            key = _normal(requirement)
                            if key and key in _normal(excerpt):
                                originals.setdefault(key, " ".join(requirement.split()))
                                candidates.add(key)
                                votes = all_votes.setdefault(key, {})
                                votes.setdefault(_normal(name).casefold(), set()).add(kind)
            # Retain the complete source requirements for controls identified by
            # Gemma, including body changes that leave the title unchanged.
            for block in re.split(r"\n\s*\n", content):
                title, *details = block.splitlines()
                title_key = _normal(title)
                if title_key in candidates:
                    for detail in details:
                        label, separator, requirement = detail.partition(": ")
                        if separator and label in {"Description", "Remediation"}:
                            key = _normal(requirement)
                            originals.setdefault(key, requirement)
                            candidates.add(key)
                            body_parents.setdefault(key, set()).add(title_key)
                            votes = all_votes.setdefault(key, {})
                            for name, kinds in all_votes[title_key].items():
                                votes.setdefault(name, set()).update(kinds)
            if not candidates:
                write_model_log(records, destination / "llm-output.txt")
                raise ValueError(f"Gemma extracted no source-supported requirements from {path}")
            cache[content] = candidates
    # Resolve body names after all documents have voted on their shared titles.
    for key, parents in body_parents.items():
        for parent in parents:
            for name, kinds in all_votes[parent].items():
                all_votes[key].setdefault(name, set()).update(kinds)
    # Share names for identical requirements so model wording cannot manufacture
    # differences between unchanged requirements in the two documents.
    for index, (path, content) in enumerate(documents, start=1):
        grouped = {}
        for requirement in sorted(cache[content]):
            votes = all_votes[requirement]
            name = min(votes, key=lambda label: (-len(votes[label]), label))
            grouped.setdefault(name, []).append(originals[requirement])
        elements = {
                f"element{number}": {"name": name, "requirements": requirements}
                for number, (name, requirements) in enumerate(sorted(grouped.items()), start=1)
        }
        suffix = f"-input{index}" if documents[0][0].stem.casefold() == documents[1][0].stem.casefold() else ""
        output = destination / f"{path.stem}{suffix}-kdes.yaml"
        output.write_text(yaml.safe_dump(elements, sort_keys=False, allow_unicode=True), encoding="utf-8")
        paths.append(output)
    return paths, records


def write_model_log(records, output):
    sections = [
        f"*Input*\n{label}\n*LLM Name*\n{MODEL}\n*Prompt Used*\n{prompt}\n"
        f"*Prompt Type*\n{kind}\n*LLM Output*\n{reply}\n"
        for label, kind, prompt, reply in records
    ]
    Path(output).write_text("\n".join(sections), encoding="utf-8")


