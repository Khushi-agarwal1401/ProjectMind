import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from pathlib import Path

from projectmind.cli import main
from projectmind.contracts import write_contract


@unittest.skipUnless(shutil.which("git"), "local contract protocol needs git")
class ProtocolTests(unittest.TestCase):
    def _call(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(argv)
        return code, json.loads(out.getvalue()) if out.getvalue().strip().startswith(("{", "[")) else out.getvalue()

    def test_contract_approval_start_search_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "pm@example.invalid"], ["git", "config", "user.name", "ProjectMind"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            state = repo / ".projectmind"
            state.mkdir()
            contract = {"schema_version": 1, "id": "CHG-1", "title": "Return value", "why": "Callers need a stable value.",
                        "criteria": [{"id": "AC-1", "text": "get_value returns 1", "steps": ["call get_value"]}],
                        "allowed_paths": ["src"], "preserve": ["existing exports"], "out_of_scope": ["database"],
                        "edge": ["unknown key"], "open_questions": []}
            write_contract(state / "contract.toml", contract)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                code, approval = self._call(["contract", "approve", "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(approval["contract_id"], "CHG-1")
                code, started = self._call(["start", "--json"])
                self.assertEqual(code, 0)
                self.assertTrue(Path(started["worktree"]).exists())
                code, found = self._call(["search", "stable value", "--json"])
                self.assertEqual(code, 0)
                self.assertTrue(found)
                code, history = self._call(["history", "--json"])
                self.assertEqual((code, history), (0, []))
            finally:
                os.chdir(previous)

    def test_import_creates_incomplete_proposal_without_inventing_criteria(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            try:
                os.chdir(tmp)
                code, result = self._call(["contract", "import", "--text", "Add cancellation\nUsers can cancel a plan.", "--json"])
                proposal = tomllib.loads(Path(".projectmind/contract.toml").read_text(encoding="utf-8"))
                self.assertEqual(code, 0)
                self.assertEqual(result["status"], "imported as a proposal; review criteria and scope")
                self.assertEqual(proposal["criteria"], [])
                self.assertEqual(proposal["title"], "Add cancellation")
            finally:
                os.chdir(previous)

    @unittest.skipUnless(shutil.which("git"), "locked behavior verification needs git")
    def test_approved_locked_cli_behavior_check_runs_through_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "marker.txt").write_text("old\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "pm@example.invalid"],
                            ["git", "config", "user.name", "ProjectMind"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            (repo / "marker.txt").write_text("new\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-qm", "head"], cwd=repo, check=True, capture_output=True)
            state = repo / ".projectmind"
            state.mkdir()
            contract = {"schema_version": 1, "id": "CLI-BEHAVIOR", "title": "CLI result", "why": "Users need the new marker.",
                        "criteria": [{"id": "AC-1", "text": "The CLI prints new.", "steps": [
                            "run python3 -c 'from pathlib import Path; print(Path(\"marker.txt\").read_text())'", "expect_stdout_contains new"]}],
                        "allowed_paths": ["marker.txt"], "preserve": ["marker output"], "out_of_scope": ["network"], "edge": ["missing marker"], "open_questions": []}
            write_contract(state / "contract.toml", contract)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                code, _ = self._call(["contract", "approve", "--json"])
                self.assertEqual(code, 0)
                code, generated = self._call(["checks", "generate", "--json"])
                self.assertEqual(code, 0)
                self.assertTrue(generated["checks"][0]["valid"])
                code, _ = self._call(["checks", "lock", "--json"])
                self.assertEqual(code, 0)
                with patch.dict(os.environ, {"PROJECTMIND_CONFIG_DIR": str(repo / "user-config")}):
                    code, report = self._call(["verify", "--base", "HEAD~1", "--head", "HEAD", "--yes", "--max-mutants", "0", "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(report["behavior_results"]["criteria"]["AC-1"]["classification"], "discriminating")
                self.assertEqual(report["criteria"]["AC-1"]["status"], "proven")
                self.assertTrue(report["behavior_checks"]["approved"])
            finally:
                os.chdir(previous)

    @unittest.skipUnless(shutil.which("pytest"), "verification acceptance needs pytest")
    def test_verified_contract_history_and_human_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "shop").mkdir()
            (repo / "tests").mkdir()
            (repo / "shop" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "shop" / "cart.py").write_text("def apply_discount(amount, percent):\n    return amount\n", encoding="utf-8")
            (repo / "tests" / "test_legacy.py").write_text("from shop.cart import apply_discount\ndef test_preserve_discount_at_zero():\n    assert apply_discount(100, 0) == 100\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "pm@example.invalid"], ["git", "config", "user.name", "ProjectMind"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            (repo / "shop" / "cart.py").write_text("def apply_discount(amount, percent):\n    if percent > 100:\n        raise ValueError('percent must be at most 100')\n    return amount * (1 - percent / 100)\n", encoding="utf-8")
            (repo / "tests" / "test_discount.py").write_text('"""covers: AC-1"""\nfrom shop.cart import apply_discount\ndef test_exact_discount():\n    assert apply_discount(100, 10) == 90\n', encoding="utf-8")
            (repo / "tests" / "test_invalid.py").write_text('"""covers: AC-2"""\nimport pytest\nfrom shop.cart import apply_discount\ndef test_invalid_percent():\n    with pytest.raises(ValueError):\n        apply_discount(100, 101)\n', encoding="utf-8")
            for command in (["git", "add", "."], ["git", "commit", "-qm", "change"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            state = repo / ".projectmind"
            state.mkdir()
            contract = {"schema_version": 1, "id": "CHG-DISCOUNT", "title": "Percentage discount", "why": "Shoppers need a percentage discount.",
                        "criteria": [{"id": "AC-1", "text": "10 percent off 100.00 totals 90.00", "steps": ["call discount with 100 and 10"]},
                                     {"id": "AC-2", "text": "discount above 100 percent raises ValueError", "steps": ["call discount with 101"]}],
                        "allowed_paths": ["shop", "tests"], "allowed_dependencies": [], "preserve": ["zero percent keeps the original amount"],
                        "out_of_scope": ["tax calculation"], "error_criteria": ["over 100 percent raises ValueError"], "open_questions": []}
            write_contract(state / "contract.toml", contract)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                code, _ = self._call(["contract", "approve", "--json"])
                self.assertEqual(code, 0)
                with patch.dict(os.environ, {"PROJECTMIND_CONFIG_DIR": str(repo / "user-config")}):
                    code, report = self._call(["verify", "--base", "HEAD~1", "--head", "HEAD", "--yes", "--max-mutants", "30", "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(report["trust_grade"], "High")
                self.assertEqual(report["gate"]["verdict"], "PASS")
                self.assertEqual([v["status"] for v in report["criteria"].values()], ["proven", "proven"])
                for result in report["criteria"].values():
                    self.assertIn(result["grade"], {"Verified-High", "Verified-Medium", "Low-Confidence", "Unverified", "Broken", "Flaky"})
                    self.assertIn("ratio", result["coverage"])
                    self.assertIn("kill_rate", result["mutation"])
                    self.assertTrue(result["covering_tests"])
                head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
                code, approval = self._call(["approve", "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(approval["head"], head)
                self.assertEqual(approval["merge_command"], f"git merge {head}")
                self.assertEqual(subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip(), head)
                code, history = self._call(["history", "--json"])
                self.assertEqual(code, 0)
                self.assertEqual(len(history), 1)
                code, found = self._call(["search", "percentage discount", "--json"])
                self.assertEqual(code, 0)
                self.assertTrue(found)
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
