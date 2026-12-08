import unittest
from unittest import mock

from projectmind.engine import changed_lines, classify_test, clean_subprocess_env, gate, grade, grade_evidence, mutation_candidates
from projectmind.explanations import CATALOG, explain


class EngineTests(unittest.TestCase):
    def test_changed_line_extraction(self):
        diff = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,2 +1,3 @@
 old()
+new_call()
+# comment
"""
        self.assertEqual(changed_lines(diff), {"a.py": {2}})

    def test_changed_lines_exclude_python_docstrings_when_head_is_available(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text('''"""module docs
second line"""
def run():
    """function docs"""
    return 2
''', encoding="utf-8")
            diff = """--- a/a.py
+++ b/a.py
@@ -0,0 +1,5 @@
+\"\"\"module docs
+second line\"\"\"
+def run():
+    \"\"\"function docs\"\"\"
+    return 2
"""
            self.assertEqual(changed_lines(diff, root), {"a.py": {3, 5}})

    def test_changed_line_docstring_scan_ignores_expression_bodies(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("def run():\n    transform = lambda value: value.attr\n    return transform(None)\n", encoding="utf-8")
            diff = "--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,3 @@\n def run():\n+    transform = lambda value: value.attr\n     return transform(None)\n"
            self.assertEqual(changed_lines(diff, root), {"a.py": {2}})

    def test_test_classification(self):
        self.assertEqual(classify_test("passed", "passed"), "non_discriminating")
        self.assertEqual(classify_test("import_error", "passed"), "weak_discriminating")
        self.assertEqual(classify_test("failed", "passed"), "discriminating")
        self.assertEqual(classify_test("failed", "failed"), "failing_after")

    def test_grade_and_gate(self):
        self.assertEqual(grade(.9, .9, True), "High")
        self.assertEqual(grade(.9, .6, True), "Medium")
        self.assertEqual(grade(.4, .9, True), "Low")
        self.assertEqual(grade(None, None, False), "Unverified")
        self.assertEqual(grade(.9, .9, True, failed=True), "Broken")
        self.assertEqual(gate("High", [], True)[0], "PASS")
        self.assertEqual(gate("Broken", [], True)[0], "BLOCK")
        self.assertEqual(gate("High", [], False)[0], "REVIEW")
        self.assertEqual(gate("High", [], True, criteria_proven=False)[0], "REVIEW")
        self.assertEqual(gate("High", [], True, contract_warnings=True)[0], "REVIEW")
        self.assertEqual(gate("High", [], True, tampered=True)[0], "BLOCK")

    def test_shared_evidence_grade_thresholds_and_weakening_cap(self):
        self.assertEqual(grade_evidence("passed", [], False, .9, .9, ["discriminating"]), "High")
        self.assertEqual(grade_evidence("passed", [], False, .9, .6, ["discriminating"]), "Medium")
        self.assertEqual(grade_evidence("passed", [], False, .9, .9, ["non_discriminating"]), "Low")
        self.assertEqual(grade_evidence("passed", [], False, None, None, []), "Unverified")
        self.assertEqual(grade_evidence("passed", [], False, .9, .9, ["discriminating"], weakened_tests=True), "Low")
        self.assertEqual(grade_evidence("passed", ["case"], False, .9, .9, ["discriminating"]), "Broken")

    def test_explanations_have_all_fields(self):
        self.assertTrue(CATALOG)
        for key in CATALOG:
            self.assertEqual(set(explain(key)), {"meaning", "why_it_matters", "next_step"})
        for key in ("Verified-High", "Verified-Medium", "Low-Confidence", "Flaky"):
            self.assertEqual(set(explain(key)), {"meaning", "why_it_matters", "next_step"})

    def test_mutation_candidates_are_changed_line_limited_and_stable(self):
        source = "def f(x):\n    if x > 1 and x != 4:\n        return x + 2\n    return False\n"
        one = mutation_candidates(source, {2, 3, 4})
        two = mutation_candidates(source, {2, 3, 4})
        self.assertEqual(one, two)
        self.assertTrue(one)
        self.assertTrue(all(item["line"] in {2, 3, 4} for item in one))
        self.assertIn("return_none", {item["operator"] for item in one})
        self.assertTrue(any(item["operator"] == "and" for item in one))
        candidate = next(item for item in one if item["operator"] == ">")
        mutated = source[:candidate["start"]] + candidate["mutated"] + source[candidate["end"]:]
        self.assertIn("x <= 1", mutated)
        self.assertIn("return x + 2", mutated)

    def test_clean_subprocess_env_strips_secrets_and_preserves_windows_system_vars(self):
        fake_env = {
            "PATH": "/usr/bin",
            "GITHUB_TOKEN": "secret-token",
            "SYSTEMROOT": "C:\\Windows",
            "COMSPEC": "C:\\Windows\\System32\\cmd.exe",
            "TEMP": "C:\\Temp",
        }
        with mock.patch("projectmind.engine.os.environ", fake_env), mock.patch("projectmind.engine.os.name", "nt"):
            env = clean_subprocess_env({"PORT": "8000"})
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["PORT"], "8000")
        self.assertEqual(env["SYSTEMROOT"], "C:\\Windows")
        self.assertEqual(env["COMSPEC"], "C:\\Windows\\System32\\cmd.exe")
        self.assertEqual(env["TEMP"], "C:\\Temp")
        self.assertNotIn("GITHUB_TOKEN", env)

        with mock.patch("projectmind.engine.os.environ", fake_env), mock.patch("projectmind.engine.os.name", "posix"):
            posix_env = clean_subprocess_env()
        self.assertEqual(posix_env, {"PATH": "/usr/bin", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"})


if __name__ == "__main__":
    unittest.main()
