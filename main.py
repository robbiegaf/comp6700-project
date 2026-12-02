"""Command-line entry point for CIS Docker Drift."""

import argparse
import shutil
from pathlib import Path
from zipfile import BadZipFile, is_zipfile

from comparator import compare_names, compare_requirements, load_kdes
from executor import load_differences, map_rules, run_hadolint, write_scan_csv
from extractor import MODEL, extract_kdes, validate_documents, write_model_log


def gemma_generator(model_path):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    tokenizer.padding_side = "left"
    model = AutoModelForCausalLM.from_pretrained(
        model_path, torch_dtype=torch.float16 if device == "cuda" else torch.float32,
    ).to(device).eval()

    def generate_many(prompts):
        inputs = tokenizer.apply_chat_template(
            [[{"role": "user", "content": prompt}] for prompt in prompts],
            add_generation_prompt=True,
            tokenize=True,
            padding=True,
            return_dict=True,
            return_tensors="pt",
        ).to(device)
        with torch.inference_mode():
            tokens = model.generate(**inputs, do_sample=False, max_new_tokens=2048)
        return tokenizer.batch_decode(tokens[:, inputs.input_ids.shape[1]:], skip_special_tokens=True)

    def generate(prompt):
        return generate_many([prompt])[0]

    generate.generate_many = generate_many
    return generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_pdf", type=Path)
    parser.add_argument("new_pdf", type=Path)
    parser.add_argument("dockerfiles_zip", type=Path)
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--hadolint", default="hadolint", help="Hadolint command or path")
    parser.add_argument("--model", default=MODEL, help="official model ID or local Gemma 3 1B checkpoint")
    parser.add_argument("--trusted-registry", action="append", default=[], help="approved registry for DL3026")
    args = parser.parse_args()

    try:
        if args.model != MODEL and not Path(args.model).is_dir():
            raise ValueError(f"Use {MODEL} or a local copy of that checkpoint")
        documents = validate_documents(args.old_pdf, args.new_pdf)
        if not args.dockerfiles_zip.is_file():
            raise ValueError(f"Dockerfile ZIP is missing: {args.dockerfiles_zip}")
        if not is_zipfile(args.dockerfiles_zip):
            raise ValueError(f"Expected a valid Dockerfile ZIP: {args.dockerfiles_zip}")
        hadolint = shutil.which(args.hadolint)
        if not hadolint:
            raise ValueError(f"Hadolint executable is unavailable: {args.hadolint}")
        generator = gemma_generator(args.model)
        paths, records = extract_kdes(documents, generator, args.output)
        write_model_log(records, args.output / "llmOutput.txt")
        kdes = load_kdes(*paths)
        names = compare_names(kdes, args.output / "elementNames.txt")
        requirements = compare_requirements(kdes, args.output / "elementRequirements.txt")
        rules = map_rules(load_differences(names, requirements), args.output / "hadolintRules.txt")
        findings = run_hadolint(rules, args.dockerfiles_zip, hadolint, args.trusted_registry)
        write_scan_csv(findings, args.output / "hadolintResults.csv")
    except (OSError, ValueError, RuntimeError, ImportError, BadZipFile) as exc:
        parser.exit(1, f"Error: {exc}\n")
    print(f"Reports written to {args.output.resolve()}")


if __name__ == "__main__":
    main()
