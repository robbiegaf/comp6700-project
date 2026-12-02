"""Compare normalized KDE names and requirements from two YAML artifacts."""

import csv

import yaml

NO_NAMES = "NO DIFFERENCES IN REGARDS TO ELEMENT NAMES"
NO_REQUIREMENTS = "NO DIFFERENCES IN REGARDS TO ELEMENT REQUIREMENTS"


def load_kdes(first, second):
    documents = []
    for path in (first, second):
        with open(path, encoding="utf-8") as stream:
            entries = yaml.safe_load(stream)
        if not isinstance(entries, dict):
            raise ValueError(f"Expected a KDE mapping in {path}")
        elements = {}
        for entry in entries.values():
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("name"), str)
                or not entry["name"].strip()
                or not isinstance(entry.get("requirements"), list)
                or any(not isinstance(value, str) or not value.strip() for value in entry["requirements"])
            ):
                raise ValueError(f"Invalid KDE entry in {path}: {entry!r}")
            name = " ".join(entry["name"].casefold().split())
            elements.setdefault(name, set()).update(
                " ".join(value.split()) for value in entry["requirements"]
            )
        documents.append(elements)
    return documents


def compare_names(documents, output):
    first, second = documents
    names = sorted(first.keys() ^ second.keys())
    with open(output, "w", encoding="utf-8") as stream:
        stream.write("\n".join(names or [NO_NAMES]) + "\n")
    return output


def compare_requirements(documents, output):
    first, second = documents
    differences = [
        (name, requirement)
        for name in sorted(first.keys() | second.keys())
        for requirement in sorted(first.get(name, set()) ^ second.get(name, set()))
    ]
    with open(output, "w", encoding="utf-8", newline="") as stream:
        if differences:
            csv.writer(stream).writerows(differences)
        else:
            stream.write(NO_REQUIREMENTS + "\n")
    return output
