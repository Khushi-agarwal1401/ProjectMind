import tempfile
import unittest
from pathlib import Path
import contextlib
import io
import json
import os
import subprocess
import shutil
from unittest.mock import patch

from projectmind.cli import main
from projectmind.integrity import SECURITY_RULES, analyze_integrity, path_is_allowed, test_weakening as detect_test_weakening


class IntegrityTests(unittest.TestCase):
    def test_changed_line_security_rules_include_plain_traps(self):
        true_positives = [
            "result = eval(user_input)",
            "subprocess.run(command, shell=True)",
            "data = pickle.loads(blob)",
            "password = '1234567890'",
            "cursor.execute(f'SELECT * FROM t WHERE id={item}')",
            "requests.get(url, verify=False)",
        ]
        for line in true_positives:
            self.assertTrue(any(pattern.search(line) for _, _, pattern, _ in SECURITY_RULES), line)
        traps = [
            "result = eval('literal expression')",
            "subprocess.run(['ls'], shell=False)",
            "data = yaml.load(text, Loader=yaml.SafeLoader)",
            "requests.get(url, verify=True)",
            "cursor.execute('SELECT * FROM t WHERE id=?', (item,))",
            "api_key = 'short'",
        ]
        for line in traps:
            self.assertFalse(any(pattern.search(line) for _, _, pattern, _ in SECURITY_RULES), line)
        print("security detector fixture precision: 6/6 true positives; 6/6 traps rejected")

    def test_scope_detector_fixture_precision(self):
        allowed = ["src", "tests", "data/*.json", "config.toml"]
        positives = ["outside.py", "docs/guide.txt", "app/route.py", "src2/module.py", "data/private/file.json"]
        traps = ["src/core.py", "src/nested/file.py", "tests/test_app.py", "data/config.json", "config.toml"]
        tp = sum(not path_is_allowed(path, allowed) for path in positives)
        tn = sum(path_is_allowed(path, allowed) for path in traps)
        self.assertEqual(tp, len(positives))
        self.assertEqual(tn, len(traps))
        print(f"scope detector fixture precision: {tp}/{len(positives)} true positives; {tn}/{len(traps)} traps rejected")

    def test_scope_accountability_and_security_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            tree = repo / "tree"
            (tree / "src").mkdir(parents=True)
            (tree / "src" / "unsafe.py").write_text("def run(user):\n    eval(user)\n    return 1\n", encoding="utf-8")
            diff = """diff --git a/src/unsafe.py b/src/unsafe.py
--- a/src/unsafe.py
+++ b/src/unsafe.py
@@ -0,0 +1,3 @@
+def run(user):
+    eval(user)
+    return 1
"""
            result = analyze_integrity(repo, tree, diff, {"allowed_paths": ["src"], "criteria": [{"id": "AC-1", "text": "Call run with user input."}]})
            self.assertEqual(result["accountability"]["ratio"], 1.0)
            self.assertIn("SEC-1", {flag["kind"] for flag in result["flags"]})
            deleted = """diff --git a/legacy.py b/legacy.py
--- a/legacy.py
+++ b/legacy.py
@@ -2 +1,0 @@
-return old_value
"""
            result = analyze_integrity(repo, tree, deleted, {"allowed_paths": ["src"]})
            self.assertIn("overridden_existing_code", {flag["kind"] for flag in result["flags"]})

    def test_scope_drift_and_test_weakening(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before, after = root / "before", root / "after"
            (before / "tests").mkdir(parents=True)
            (after / "tests").mkdir(parents=True)
            (before / "tests" / "test_a.py").write_text("import pytest\ndef test_value():\n    assert 1 == 1\n    assert 2 == 2\ndef test_raises():\n    with pytest.raises(ValueError):\n        fail()\ndef test_swallows():\n    assert action() == 1\ndef test_truthy():\n    assert action() > 0\ndef test_present():\n    assert get() == 1\ndef test_deleted():\n    assert 3 == 3\n", encoding="utf-8")
            (after / "tests" / "test_a.py").write_text("import pytest\n@pytest.mark.skip\ndef test_value():\n    assert True\ndef test_raises():\n    fail()\ndef test_swallows():\n    try:\n        action()\n    except:\n        pass\ndef test_truthy():\n    assert action()\ndef test_present():\n    assert get() is not None\n", encoding="utf-8")
            flags = detect_test_weakening(before, after, ["tests/test_a.py"])
            reasons = "; ".join(flag["reason"] for flag in flags)
            for expected in ("assertion count decreased", "pytest.raises usage decreased", "expected literal changed", "assertion comparison changed", "skip, skipif or xfail decorator was added", "assert True was added", "truthiness or non-None", "swallows exceptions", "test function was deleted"):
                self.assertIn(expected, reasons)
            for flag in flags:
                self.assertLessEqual(len(flag.get("before", [])), 5)
                self.assertLessEqual(len(flag.get("after", [])), 5)

    def test_new_dependencies_and_public_api_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            base, head = repo / "base", repo / "head"
            (base / "src").mkdir(parents=True)
            (head / "src").mkdir(parents=True)
            (base / "src" / "api.py").write_text("def old():\n    return 1\n", encoding="utf-8")
            (head / "src" / "api.py").write_text("def old():\n    return 1\n\ndef added_api():\n    return 2\n", encoding="utf-8")
            (base / "pyproject.toml").write_text("[project]\ndependencies = []\n", encoding="utf-8")
            (head / "pyproject.toml").write_text("[project]\ndependencies = ['requests>=1']\n", encoding="utf-8")
            diff = """diff --git a/src/api.py b/src/api.py
--- a/src/api.py
+++ b/src/api.py
@@ -2,0 +3,3 @@
+
+def added_api():
+    return 2
diff --git a/pyproject.toml b/pyproject.toml
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -1,2 +1,2 @@
 [project]
-dependencies = []
+dependencies = ['requests>=1']
"""
            result = analyze_integrity(repo, head, diff, {"allowed_paths": ["src"]}, base_tree=base)
            kinds = {flag["kind"] for flag in result["flags"]}
            self.assertIn("new_dependency", kinds)
            self.assertIn("unrequested_public_api", kinds)

    @unittest.skipUnless(shutil.which("git") and shutil.which("pytest"), "CLI integration needs local git and pytest")
    def test_verify_reports_preserved_behavior_change_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src" / "value.py").write_text("def get_value():\n    return 1\n", encoding="utf-8")
            (repo / "tests" / "test_value.py").write_text("from src.value import get_value\ndef test_value():\n    assert get_value() == 1\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "pm@example.invalid"], ["git", "config", "user.name", "ProjectMind test"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            (repo / "src" / "value.py").write_text("def get_value():\n    return 2\n", encoding="utf-8")
            (repo / "tests" / "test_value.py").write_text("from src.value import get_value\ndef test_value():\n    assert get_value() == 2\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "change"], cwd=repo, check=True)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                with contextlib.redirect_stdout(io.StringIO()):
                    with patch.dict(os.environ, {"PROJECTMIND_CONFIG_DIR": str(repo / "user-config")}):
                        code = main(["verify", "--base", "HEAD~1", "--head", "HEAD", "--yes", "--max-mutants", "2", "--out", str(repo / "report")])
            finally:
                os.chdir(previous)
            report = json.loads((repo / "report" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(report["tests"]["head"]["status"], "passed")
            self.assertTrue(report["preserved_behavior"]["failures"])
            kinds = {flag["kind"] for flag in report["flags"]}
            self.assertIn("behavior_changed", kinds)
            self.assertIn("scope_drift", kinds)
            self.assertEqual(report["gate"]["verdict"], "BLOCK")


if __name__ == "__main__":
    unittest.main()
