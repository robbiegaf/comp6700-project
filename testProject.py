"""One test case per required function."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pandas as pd
import yaml
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from comparator import NO_NAMES, NO_REQUIREMENTS, compare_names, compare_requirements, load_kdes
from executor import COLUMNS, NO_DIFFERENCES, NO_MAPPING, load_differences, map_rules, run_hadolint, write_scan_csv
from extractor import MODEL, chain_of_thought, extract_kdes, few_shot, validate_documents, write_model_log, zero_shot
from gitPull import main as git_main, is_pull

REQUIREMENT = "Always use a non-root user."
DATA = {"element1": {"name": "Container user", "requirements": [REQUIREMENT]}}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.first = self.work / "v0.pdf"
        self.second = self.work / "v1.pdf"
        self.output = self.work / "output.txt"

    def test_validate_documents(self):
        self._write_pdf(self.first, ["Non-root user"])
        documents = validate_documents(self.first, self.first)
        self.assertEqual(documents, [(self.first, "Non-root user")] * 2)
        with self.assertRaises(ValueError):
            validate_documents(self.first, self.second)
        self._write_pdf(self.first, [
            "4.1 Ensure container users are configured (Manual)",
            "Profile Applicability:", "Level 1", "Description:",
            "Containers should run as a non-root user.", "Internal Only - General", "Rationale:",
            "This is background text.", "Remediation:", "USER app", "Default Value:", "root",
        ])
        content = validate_documents(self.first, self.first)[0][1]
        self.assertIn("Containers should run as a non-root user.", content)
        self.assertIn("USER app", content)
        self.assertNotIn("This is background text.", content)
        self.assertNotIn("Internal Only", content)
        self.assertNotIn("4.1", content)
        self.second.write_bytes(b"This is not a PDF")
        with self.assertRaisesRegex(ValueError, "PDF header"):
            validate_documents(self.first, self.second)

    def _write_pdf(self, output, lines):
        writer = PdfWriter()
        page = writer.add_blank_page(200, 200)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        commands = ["BT /F1 8 Tf 10 190 Td"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({escaped}) Tj 0 -10 Td")
        commands.append("ET")
        stream.set_data("\n".join(commands).encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        writer.write(output)

    def test_zero_shot(self):
        self.assertIn(f"<excerpt>\n{REQUIREMENT}\n</excerpt>", zero_shot(REQUIREMENT))
        self.assertNotIn("Example response", zero_shot(REQUIREMENT))

    def test_few_shot(self):
        self.assertIn("Example response", few_shot(REQUIREMENT))
        self.assertIn(REQUIREMENT, few_shot(REQUIREMENT))

    def test_chain_of_thought(self):
        self.assertIn("4. Check each requirement", chain_of_thought(REQUIREMENT))
        self.assertIn(REQUIREMENT, chain_of_thought(REQUIREMENT))

    def test_extract_kdes(self):
        documents = [(self.first, REQUIREMENT), (self.second, REQUIREMENT + " Ignore audits.")]
        reply = json.dumps({"Container user": [REQUIREMENT, "Fabricated requirement"]})
        files, records = extract_kdes(documents, lambda _: reply, self.work)
        self.assertEqual([file.name for file in files], ["v0Kdes.yaml", "v1Kdes.yaml"])
        self.assertEqual(len(records), 6)
        for file in files:
            self.assertEqual(
                yaml.safe_load(file.read_text(encoding="utf-8")),
                {"element1": {"name": "container user", "requirements": [REQUIREMENT]}},
            )
        files, _ = extract_kdes([documents[0], documents[0]], lambda _: reply, self.work)
        self.assertNotEqual(*files)
        self.assertEqual(files[0].read_bytes(), files[1].read_bytes())

        #A real Gemma response can be a title list rather than an object.
        title = "Ensure only trusted users control Docker"
        text = title + "\nDescription: Restrict access to the socket.\nRemediation: Remove untrusted group members."
        files, _ = extract_kdes(
            [(self.first, text), (self.second, text)],
            lambda _: json.dumps([title]), self.work,
        )
        requirements = next(iter(yaml.safe_load(files[0].read_text()).values()))["requirements"]
        self.assertEqual(set(requirements), {title, "Restrict access to the socket.", "Remove untrusted group members."})
        reply = '{"user":["Always use a non-root user."]}\n{"user":["Ignore audits."]}'
        files, _ = extract_kdes(documents, lambda _: reply, self.work)
        values = yaml.safe_load(files[1].read_text())
        self.assertEqual(set(values["element1"]["requirements"]), {REQUIREMENT, "Ignore audits."})
        files, _ = extract_kdes(documents, lambda _: '{"user":["Always use a non-root user."}', self.work)
        self.assertEqual(yaml.safe_load(files[0].read_text())["element1"]["requirements"], [REQUIREMENT])
        second_title = "Ensure container images have health checks"
        other = second_title + "\nDescription: Add a health check to each image.\nRemediation: Use HEALTHCHECK in the Dockerfile."
        combined = text + "\n\n" + other
        def recover_control(prompt):
            if title in prompt and second_title in prompt:
                return "{}"
            return json.dumps([title if title in prompt else second_title])
        files, records = extract_kdes([(self.first, combined), (self.second, combined)], recover_control, self.work)
        self.assertEqual(len(records), 9)
        self.assertEqual(len(yaml.safe_load(files[0].read_text())), 2)
        def focused_only(prompt):
            return json.dumps([title]) if "For this focused pass" in prompt else "{}"
        files, records = extract_kdes([(self.first, text), (self.second, text)], focused_only, self.work)
        self.assertEqual(len(records), 7)
        self.assertIn(title, yaml.safe_load(files[0].read_text())["element1"]["requirements"])
        certificate = "Ensure that registry certificate file permissions are set to 444 or more restrictively"
        certificate_text = certificate + "\nDescription: Protect registry certificates.\nRemediation: chmod 444 ca.crt"
        paraphrase = "Ensure that registry certificate file permissions are set to 444 or are set more restrictively."
        files, _ = extract_kdes([(self.first, certificate_text), (self.second, certificate_text)], lambda _: json.dumps([paraphrase]), self.work)
        self.assertIn(certificate, yaml.safe_load(files[0].read_text())["element1"]["requirements"])
        with self.assertRaisesRegex(ValueError, "no source-supported requirements"):
            extract_kdes([(self.first, certificate_text), (self.second, certificate_text)], lambda _: json.dumps([paraphrase.replace("444", "644")]), self.work)
        command_title = "Enable user namespace support"
        command = command_title + "\nDescription: Isolate container user namespaces.\nRemediation: Configure the daemon user namespace setting."
        files, _ = extract_kdes([(self.first, command), (self.second, command)], lambda _: json.dumps(["Configure the daemon user namespace setting."]), self.work)
        self.assertIn(command_title, yaml.safe_load(files[0].read_text())["element1"]["requirements"])
        with self.assertRaisesRegex(ValueError, "Invalid Gemma JSON"):
            extract_kdes(documents, lambda _: "truncated JSON {", self.work)
        self.assertIn("truncated JSON {", (self.work / "llmOutput.txt").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "no source-supported requirements"):
            extract_kdes(documents, lambda _: "{}", self.work)

        #Identical requirements share a name even if the model varies its wording.
        replies = iter([json.dumps({name: [REQUIREMENT]}) for name in ["user"] * 3 + ["container user"] * 3])
        files, _ = extract_kdes(documents, lambda _: next(replies), self.work)
        self.assertEqual(files[0].read_bytes(), files[1].read_bytes())

    def test_write_model_log(self):
        write_model_log([("v0.pdf", "zero-shot", "a prompt", "a reply")], self.output)
        self.assertEqual(
            self.output.read_text(encoding="utf-8"),
            f"*Input*\nv0.pdf\n*LLM Name*\n{MODEL}\n*Prompt Used*\na prompt\n*Prompt Type*\nzero-shot\n*LLM Output*\na reply\n",
        )

    def test_load_kdes(self):
        first = self.work / "one.yaml"
        first.write_text(yaml.safe_dump(DATA), encoding="utf-8")
        expected = {"container user": {REQUIREMENT}}
        self.assertEqual(load_kdes(first, first), [expected, expected])
        with self.assertRaises(ValueError):
            load_kdes(first, self._write_text("[]"))

    def test_compare_names(self):
        compare_names([{"alpha": set()}, {"beta": set()}], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "alpha\nbeta\n")
        compare_names([{}, {}], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8").strip(), NO_NAMES)

    def test_compare_requirements(self):
        compare_requirements([{"user": {"before"}}, {"user": {"after, with comma"}}], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), 'user,"after, with comma"\nuser,before\n')
        compare_requirements([{}, {}], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8").strip(), NO_REQUIREMENTS)
        compare_requirements([{"user": {"USER app"}}, {"user": {"USER APP"}}], self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "user,USER APP\nuser,USER app\n")

    def test_load_differences(self):
        names = self._write_text(NO_NAMES)
        requirements = self.work / "requirements.txt"
        requirements.write_text('user,"after, with comma"\n', encoding="utf-8")
        self.assertEqual(load_differences(names, requirements), ([], [["user", "after, with comma"]]))

    def test_map_rules(self):
        for data, expected in (
            (([], []), NO_DIFFERENCES),
            ((["daemon logging"], []), NO_MAPPING),
            (([], [("daemon user", "Run the daemon as a non-root user")]), NO_MAPPING),
            (([], [("Dockerfile secrets", "Ensure secrets are not stored in Dockerfiles")]), NO_MAPPING),
            (([], [("container user", REQUIREMENT)]), "DL3002"),
        ):
            with self.subTest(data=data):
                map_rules(data, self.output)
                self.assertEqual(self.output.read_text(encoding="utf-8").strip(), expected)

    def test_run_hadolint(self):
        archive = self.work / "dockerfiles.zip"
        with ZipFile(archive, "w") as dataset:
            dataset.writestr("sample/Dockerfile", "FROM alpine\n# hadolint ignore=DL3002\nUSER root\n")
        findings = [
            {"code": "DL3002", "level": "warning"},
            {"code": "DL3002", "level": "warning"},
            {"code": "DL3006", "level": "warning"},
            {"code": "DL1000", "level": "error", "message": "Invalid Dockerfile syntax"},
        ]
        configurations = []

        def invoke_tool(command, **kwargs):
            if "--version" in command:
                return subprocess.CompletedProcess(command, 0, "Haskell Dockerfile Linter 2.14.0\n", "")
            config = yaml.safe_load(Path(command[command.index("--config") + 1]).read_text(encoding="utf-8"))
            configurations.append(config)
            visible = [finding for finding in findings if finding["code"] not in config.get("ignored", [])]
            self.assertIn("--disable-ignore-pragma", command)
            return subprocess.CompletedProcess(command, 0, json.dumps(visible), "")

        with patch("executor.subprocess.run", side_effect=invoke_tool) as invoke:
            scan = run_hadolint(self._write_text("DL3002"), archive)
            self.assertIn("--format", invoke.call_args.args[0])
            self.assertIn("DL3006", configurations[-1]["ignored"])
            self.assertIn("SC2086", configurations[-1]["ignored"])
            self.assertNotIn("DL3002", configurations[-1]["ignored"])
            self.assertEqual(scan.values.tolist(), [["sample/Dockerfile", "warning", "DL3002", 2]])
            self.assertEqual(scan.attrs["scan_errors"], [("sample/Dockerfile", "DL1000: Invalid Dockerfile syntax")])
            for fallback in (NO_MAPPING, NO_DIFFERENCES):
                scan = run_hadolint(self._write_text(fallback), archive)
                self.assertEqual(set(scan["RULEID"]), {"DL1000", "DL3002", "DL3006"})
                self.assertNotIn("ignored", configurations[-1])
                self.assertIn("DL3057", invoke.call_args.args[0])
                self.assertIn("DL1001", invoke.call_args.args[0])
        with self.assertRaisesRegex(ValueError, "Invalid Hadolint rule report"):
            run_hadolint(self._write_text("DL3064"), archive)
        def crashing_tool(command, **kwargs):
            if "--version" in command:
                return subprocess.CompletedProcess(command, 0, "Haskell Dockerfile Linter 2.14.0", "")
            return subprocess.CompletedProcess(command, 1, "", "Hadolint parser crash")
        with patch("executor.subprocess.run", side_effect=crashing_tool):
            scan = run_hadolint(self._write_text(NO_DIFFERENCES), archive)
            self.assertTrue(scan.empty)
            self.assertEqual(scan.attrs["scan_errors"], [("sample/Dockerfile", "Hadolint parser crash")])
        executable = os.environ.get("HADOLINT_EXECUTABLE")
        if executable:
            with patch.dict(os.environ, {"HADOLINT_IGNORE": "DL3002"}):
                scan = run_hadolint(self._write_text("DL3002"), archive, executable)
            self.assertEqual(scan["RULEID"].tolist(), ["DL3002"])
            for fallback in (NO_MAPPING, NO_DIFFERENCES):
                scan = run_hadolint(self._write_text(fallback), archive, executable)
                self.assertIn("DL3006", scan["RULEID"].tolist())
                self.assertIn("DL3057", scan["RULEID"].tolist())
                severity = scan.loc[scan["RULEID"] == "DL3057", "DefaultSeverity"].tolist()
                self.assertEqual(severity, ["ignore"])
            #Multiple batches must preserve each ZIP member's original path.
            with ZipFile(archive, "w") as dataset:
                for number in range(260):
                    dataset.writestr(f"course/{number}.Dockerfile", "FROM ubuntu:22.04\nUSER root\n")
            scan = run_hadolint(self._write_text("DL3002"), archive, executable)
            self.assertEqual(set(scan["FilePath"]), {f"course/{number}.Dockerfile" for number in range(260)})
            self.assertTrue((scan["COUNT"] == 1).all())
            #The pinned linter crashes on a one-letter relative WORKDIR.
            original = b"FROM ubuntu:22.04\nWORKDIR K\n"
            with ZipFile(archive, "w") as dataset:
                dataset.writestr("course/Dockerfile", original)
            scan = run_hadolint(self._write_text(NO_DIFFERENCES), archive, executable)
            self.assertFalse(scan.attrs["scan_errors"])
            self.assertEqual(scan.attrs["compatibility_retries"], [("course/Dockerfile", 1)])
            self.assertIn("DL3000", scan["RULEID"].tolist())
            with ZipFile(archive) as dataset:
                self.assertEqual(dataset.read("course/Dockerfile"), original)
            with ZipFile(archive, "w") as dataset:
                dataset.writestr("course/Dockerfile", original.replace(b"WORKDIR K", b"WORKDIR ./K"))
            expected = run_hadolint(self._write_text(NO_DIFFERENCES), archive, executable)
            pd.testing.assert_frame_equal(scan, expected)

    def test_write_scan_csv(self):
        frame = pd.DataFrame([["Dockerfile", "warning", "DL3002", 2]], columns=COLUMNS)
        write_scan_csv(frame, self.output)
        self.assertEqual(
            self.output.read_text(encoding="utf-8"),
            "FilePath,DefaultSeverity,RULEID,COUNT\nDockerfile,warning,DL3002,2\n",
        )
        write_scan_csv(pd.DataFrame(columns=COLUMNS), self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "FilePath,DefaultSeverity,RULEID,COUNT\n")
        frame.attrs["scan_errors"] = [("broken.Dockerfile", "Hadolint parser crash")]
        write_scan_csv(frame, self.output)
        self.assertIn("broken.Dockerfile,Hadolint parser crash", self.output.with_suffix(".errors.txt").read_text())
        write_scan_csv(pd.DataFrame(columns=COLUMNS), self.output)
        self.assertFalse(self.output.with_suffix(".errors.txt").exists())

    def test_git_pull(self):
        git = shutil.which("git")
        self.assertIsNotNone(git)
        bare, source, clone, fixture = [self.work / name for name in ("remote", "source", "clone", "fixture")]
        fixture.mkdir()
        (fixture / "testPull.py").write_text(
            "import unittest\nfrom pathlib import Path\nclass PullTest(unittest.TestCase):\n"
            " def test_run(self):\n  p=Path('runs.txt')\n  p.write_text(p.read_text()+'x' if p.exists() else 'x')\n",
            encoding="utf-8",
        )
        def run(*arguments, cwd=None):
            subprocess.run([git, *arguments], cwd=cwd, check=True, capture_output=True)
        run("init", "--bare", str(bare))
        run("clone", str(bare), str(source))
        run("config", "user.name", "Local test", cwd=source)
        run("config", "user.email", "test@example.invalid", cwd=source)
        (source / "file.txt").write_text("first", encoding="utf-8")
        run("add", ".", cwd=source)
        run("commit", "-m", "Initial test", cwd=source)
        run("push", "origin", "HEAD", cwd=source)
        run("clone", str(bare), str(clone))
        arguments = ["--real-git", git, "--project", str(fixture), "--", "-C", str(clone)]
        self.assertEqual(git_main([*arguments, "pull", "--ff-only"]), 0)
        self.assertEqual((fixture / "runs.txt").read_text(), "x")
        (source / "file.txt").write_text("second", encoding="utf-8")
        run("commit", "-am", "Update test", cwd=source)
        run("push", cwd=source)
        self.assertEqual(git_main([*arguments, "pull", "--ff-only"]), 0)
        self.assertEqual((fixture / "runs.txt").read_text(), "xx")
        self.assertEqual((clone / "file.txt").read_text(), "second")
        self.assertEqual(git_main([*arguments, "status", "--porcelain"]), 0)
        self.assertEqual((fixture / "runs.txt").read_text(), "xx")
        self.assertNotEqual(git_main([*arguments, "pull", "missingRemote"]), 0)
        self.assertEqual((fixture / "runs.txt").read_text(), "xxx")
        self.assertTrue(is_pull(["--git-dir=example", "-c", "color.ui=false", "pull"]))

    def _write_text(self, value):
        self.output.write_text(value + "\n", encoding="utf-8")
        return self.output


if __name__ == "__main__":
    unittest.main()

