import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from projectmind.cli import _apply_acceptances, _flag_id, _parser, main
from projectmind.engine import gate


class T10CommandTests(unittest.TestCase):
    def test_probe_result_command_exposes_stable_json_flag(self):
        args = _parser().parse_args(["probe", "http://localhost:8000", "--json"])
        self.assertTrue(args.json)

    def invoke(self, root, args, stdin=None):
        previous = Path.cwd()
        out = io.StringIO()
        try:
            os.chdir(root)
            with contextlib.redirect_stdout(out):
                if stdin is None:
                    code = main(args)
                else:
                    import sys
                    old = sys.stdin
                    sys.stdin = io.StringIO(stdin)
                    try:
                        code = main(args)
                    finally:
                        sys.stdin = old
            return code, out.getvalue()
        finally:
            os.chdir(previous)

    def test_accept_explain_and_non_high_findings_are_visible_but_not_gate_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / ".projectmind" / "runs" / "run-1"
            state.mkdir(parents=True)
            flag = {"kind": "duplicate_code", "severity": "medium", "file": "src/a.py", "line": 5,
                    "explanation": "duplicate implementation"}
            (state / "report.json").write_text(json.dumps({"schema_version": 1, "run_id": "run-1", "flags": [flag]}))
            ident = _flag_id(flag)
            code, output = self.invoke(root, ["accept", ident, "--reason", "Shared compatibility helper", "--expires", "2099-12-31"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output)["affects_gate"], True)
            report = {"flags": [flag]}
            accepted = _apply_acceptances(root, report)
            self.assertEqual(len(accepted), 1)
            self.assertTrue(report["flags"][0]["accepted"])
            self.assertEqual(gate("High", report["flags"], True)[0], "REVIEW")
            self.assertEqual(gate("High", [item for item in report["flags"] if item not in accepted], True)[0], "PASS")
            code, output = self.invoke(root, ["explain", ident])
            self.assertEqual(code, 0)
            self.assertIn("duplicate_code", output)

    def test_calibrate_feedback_preview_and_doctor_fix_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / ".projectmind" / "runs"
            for index in range(5):
                run = state / f"run-{index}"
                run.mkdir(parents=True)
                (run / "report.json").write_text(json.dumps({"schema_version": 1, "run_id": str(index),
                    "coverage": {"ratio": .5 + index * .1}, "mutation": {"kill_rate": .4 + index * .1},
                    "evidence_backed": {"ratio": .5}, "gate": {"verdict": "REVIEW"}, "flags": []}))
            code, output = self.invoke(root, ["calibrate", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output)["runs"], 5)
            code, output = self.invoke(root, ["feedback", "--yes", "--json"])
            self.assertEqual(code, 0)
            self.assertIn('"source_included": false', output)
            with zipfile.ZipFile(root / ".projectmind/feedback.zip") as bundle:
                self.assertEqual(bundle.namelist(), ["feedback.json"])
                self.assertFalse(json.loads(bundle.read("feedback.json"))["secrets_included"])
            code, output = self.invoke(root, ["doctor", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(all(item.get("fix") for item in json.loads(output)["skipped"]))

    def test_quickstart_builds_non_destructive_contract_and_runs_safest_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "value.py").write_text("VALUE = 1\n")
            commands = [["git", "init", "-q"], ["git", "config", "user.email", "quick@example.invalid"],
                        ["git", "config", "user.name", "Quickstart Test"], ["git", "add", "."], ["git", "commit", "-qm", "initial feature"]]
            for command in commands:
                subprocess.run(command, cwd=root, check=True, capture_output=True)
            (root / "src" / "value.py").write_text("VALUE = 2\n")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "change value"], cwd=root, check=True)
            code, output = self.invoke(root, ["quickstart", "--yes", "--json"])
            self.assertEqual(code, 0, output)
            result = json.loads(output)
            self.assertEqual(result["changed_paths"], ["src/value.py"])
            self.assertFalse(result["verification"]["options"]["browser"])
            self.assertTrue((root / ".projectmind/contract.toml").is_file())
            self.assertTrue((root / ".projectmind/trusted").is_file())

    def test_trust_prompt_decline_does_not_store_acknowledgment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "trust@example.invalid"],
                            ["git", "config", "user.name", "Trust Test"], ["git", "commit", "--allow-empty", "-qm", "initial"]):
                subprocess.run(command, cwd=root, check=True, capture_output=True)
            # Refusal is exercised before Git comparison or test execution.
            code, _ = self.invoke(root, ["verify", "--base", "HEAD", "--head", "HEAD"], stdin="n\n")
            self.assertEqual(code, 2)
            self.assertFalse((root / ".projectmind/trusted").exists())


if __name__ == "__main__":
    unittest.main()
