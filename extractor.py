"""Extract and record security requirements with Gemma 3."""

import json
import re
from pathlib import Path

import yaml
from pypdf import PdfReader

MODEL = "google/gemma-3-1b-it"
PROMPTS = Path(__file__).with_name("PROMPT.md")
PROMPT_PATTERN = re.compile(r"^## ([\w-]+)\s+~~~text\n(.*?)\n~~~", re.M | re.S)
FOCUSED_SUFFIX = "\nFor this focused pass, extract the complete first line of the excerpt. It is a CIS control title. Copy that line verbatim without changing its spelling or punctuation. Return only a JSON array containing that title."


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
            plain_pages = [re.sub(r"\bInternal\s+Only\s*-\s*General\b", "", page) for page in plain_pages]
        except Exception as exc:
            raise ValueError(f"Cannot read {path}: {exc}") from exc
        controls = []
        for page_number, page in enumerate(pages):
            before_profile, marker, _ = page.partition("Profile Applicability:")
            heading = " ".join(before_profile.split())
            if marker and re.match(r"^\d+(?:\.\d+)+\s+", heading):
                #Titles alone miss requirement changes inside a control.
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
            #Plain extraction preserves words split across font spans in v2.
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
    #Keep a control and its requirements together instead of cutting sentences.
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


def _parse_reply(reply):
    def merge_pairs(pairs):
        result = {}
        for name, values in pairs:
            if name in result and isinstance(result[name], list) and isinstance(values, list):
                result[name].extend(values)
            else:
                result[name] = values
        return result

    remaining = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", reply).strip()
    stack, balanced, quoted, escaped = [], [], False, False
    for character in remaining:
        if quoted:
            balanced.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            continue
        if character == '"':
            quoted = True
        elif character in "[{":
            stack.append("]" if character == "[" else "}")
        elif character in "]}":
            while stack and stack[-1] != character:
                balanced.append(stack.pop())
            if stack:
                stack.pop()
        balanced.append(character)
    if quoted:
        raise ValueError("Unterminated Gemma string")
    remaining = "".join(balanced + stack[::-1])
    decoder, merged = json.JSONDecoder(object_pairs_hook=merge_pairs), {}
    if not remaining:
        raise ValueError("Empty Gemma response")
    while remaining:
        value, end = decoder.raw_decode(remaining)
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            value = {re.sub(r"^Ensure\s+(?:that\s+)?", "", item): [item] for item in value}
        if not isinstance(value, dict):
            raise ValueError("Expected Gemma controls")
        merged = merge_pairs([*merged.items(), *value.items()])
        remaining = remaining[end:].strip()
    return merged


def _collect_supported(response, excerpt, kind, candidates, originals, all_votes):
    def title_signature(value):
        skip = {"ensure", "that", "the", "a", "an", "is", "are", "be", "been", "has", "have", "to", "of", "or", "and"}
        return {
            word if any(character in word for character in "/.:") else word.casefold()
            for word in _normal(value).rstrip(".").split()
            if word.casefold() not in skip
        }

    titles = {block.splitlines()[0] for block in re.split(r"\n\s*\n", excerpt) if block.startswith("Ensure ")}
    for name, requirements in response.items():
        if not name.strip() or not isinstance(requirements, list):
            continue
        for requirement in requirements:
            if not isinstance(requirement, str):
                continue
            key = _normal(requirement)
            if key.endswith(".") and key not in _normal(excerpt):
                key = key[:-1]
            if key.casefold().startswith("ensure ") and key not in _normal(excerpt):
                matches = [title for title in titles if title_signature(title) == title_signature(key)]
                if len(matches) == 1:
                    key = matches[0]
            if key and key in _normal(excerpt):
                originals.setdefault(key, key)
                candidates.add(key)
                votes = all_votes.setdefault(key, {})
                votes.setdefault(_normal(name).casefold(), set()).add(kind)


def extract_kdes(documents, generate, destination):
    """Run every prompt and write one YAML artifact per input."""
    records, paths, cache, originals, all_votes = [], [], {}, {}, {}
    control_groups, selected_blocks = {}, {}
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    parse_errors = []
    for index, (path, content) in enumerate(documents, start=1):
        if content not in cache:
            candidates = set()
            excerpts = list(_excerpts(content))
            initial_count = len(excerpts)
            for number, excerpt in enumerate(excerpts, start=1):
                strategies = (
                    ("zero-shot", zero_shot), ("few-shot", few_shot),
                    ("chain-of-thought", chain_of_thought),
                )
                prompts = [builder(excerpt) for _, builder in strategies]
                try:
                    replies = generate.generate_many(prompts) if hasattr(generate, "generate_many") else [generate(prompt) for prompt in prompts]
                except Exception:
                    write_model_log(records, destination / "llmOutput.txt")
                    raise
                if len(replies) != len(prompts):
                    raise ValueError("Gemma returned an incomplete prompt batch")
                for (kind, _), prompt, reply in zip(strategies, prompts, replies):
                    records.append((f"{path.name} / excerpt {number}", kind, prompt, reply))
                    try:
                        response = _parse_reply(reply)
                    except (ValueError, TypeError) as exc:
                        parse_errors.append(f"{path.name}, {kind}, excerpt {number}: {exc}")
                        write_model_log(records, destination / "llmOutput.txt")
                        (destination / "modelErrors.txt").write_text("\n".join(parse_errors) + "\n", encoding="utf-8")
                        continue
                    _collect_supported(response, excerpt, kind, candidates, originals, all_votes)
                if number == initial_count:
                    for block in re.split(r"\n\s*\n", content):
                        structured = block.startswith("Ensure ") or any(label in block for label in ("\nDescription: ", "\nRemediation: "))
                        if structured and not any(len(key.split()) >= 4 and key in _normal(block) for key in candidates):
                            excerpts.append(block)
            for focus_number, block in enumerate(re.split(r"\n\s*\n", content), start=1):
                structured = block.startswith("Ensure ") or any(label in block for label in ("\nDescription: ", "\nRemediation: "))
                if not structured or any(len(key.split()) >= 4 and key in _normal(block) for key in candidates):
                    continue
                prompt = zero_shot(block) + FOCUSED_SUFFIX
                try:
                    reply = generate(prompt)
                except Exception:
                    write_model_log(records, destination / "llmOutput.txt")
                    raise
                records.append((f"{path.name} / excerpt {len(excerpts) + focus_number}", "zero-shot", prompt, reply))
                try:
                    _collect_supported(_parse_reply(reply), block, "zero-shot", candidates, originals, all_votes)
                except (ValueError, TypeError) as exc:
                    parse_errors.append(f"{path.name}, focused zero-shot, control {focus_number}: {exc}")
                    (destination / "modelErrors.txt").write_text("\n".join(parse_errors) + "\n", encoding="utf-8")
            control_groups[content] = {}
            selected_blocks[content] = []
            identified = set(candidates)
            for block in re.split(r"\n\s*\n", content):
                title, *details = block.splitlines()
                title_key = _normal(title)
                structured = title.startswith("Ensure ") or any(detail.startswith(("Description: ", "Remediation: ")) for detail in details)
                supported = title_key in identified or any(len(key.split()) >= 4 and key in _normal(block) for key in identified)
                if structured and supported:
                    selected_blocks[content].append(_normal(block))
                    name = re.sub(r"^Ensure\s+(?:that\s+)?", "", title).casefold()
                    group = control_groups[content].setdefault(name, {title_key})
                    originals.setdefault(title_key, title_key)
                    for detail in details:
                        label, separator, requirement = detail.partition(": ")
                        if separator and label in {"Description", "Remediation"}:
                            key = _normal(requirement)
                            originals.setdefault(key, requirement)
                            group.add(key)
            if not candidates:
                write_model_log(records, destination / "llmOutput.txt")
                if parse_errors:
                    raise ValueError(f"Invalid Gemma JSON: no usable requirements from {path}")
                raise ValueError(f"Gemma extracted no source-supported requirements from {path}")
            cache[content] = candidates
    #Share names for identical requirements so model wording cannot manufacture
    #differences between unchanged requirements in the two documents.
    for index, (path, content) in enumerate(documents, start=1):
        grouped = {name: [originals[key] for key in sorted(keys)] for name, keys in control_groups[content].items()}
        source_blocks = selected_blocks[content]
        for requirement in sorted(cache[content]):
            if any(requirement in block for block in source_blocks):
                continue
            votes = all_votes[requirement]
            name = min(votes, key=lambda label: (-len(votes[label]), label))
            grouped.setdefault(name, []).append(originals[requirement])
        elements = {
                f"element{number}": {"name": name, "requirements": requirements}
                for number, (name, requirements) in enumerate(sorted(grouped.items()), start=1)
        }
        suffix = f"Input{index}" if documents[0][0].stem.casefold() == documents[1][0].stem.casefold() else ""
        output = destination / f"{path.stem}{suffix}Kdes.yaml"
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


