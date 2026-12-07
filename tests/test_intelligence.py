import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from projectmind.intelligence import _conventions, _scan_python, analyze_impact, convention_drift, duplicate_functions, scan_repository
from projectmind.js_adapters import run_stryker


class IntelligenceTests(unittest.TestCase):
    def test_incremental_index_and_reverse_impact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "tests").mkdir()
            (root / "app" / "core.py").write_text("class ApiError(Exception): pass\ndef total(x): return {'data': x, 'error': None}\n", encoding="utf-8")
            (root / "app" / "route.py").write_text("from app.core import total\ndef route(): return total(1)\n", encoding="utf-8")
            (root / "tests" / "test_core.py").write_text("from app.core import total\ndef test_total(): assert total(1)\n", encoding="utf-8")
            (root / "db.sql").write_text("CREATE TABLE orders (id INTEGER);\n", encoding="utf-8")
            knowledge = scan_repository(root)
            self.assertEqual(knowledge["files"]["app/core.py"]["loc"], 2)
            self.assertEqual(knowledge["tables"][0]["name"], "orders")
            self.assertTrue((root / ".projectmind/knowledge.json").exists())
            digest = knowledge["files"]["app/core.py"]["sha256"]
            next_knowledge = scan_repository(root)
            self.assertEqual(next_knowledge["files"]["app/core.py"]["sha256"], digest)
            impact = analyze_impact(knowledge, ["app/core.py"])
            self.assertEqual(impact["modules"], ["app.core", "app.route", "tests.test_core"])
            self.assertEqual(impact["tests"], ["tests/test_core.py"])
            self.assertTrue(impact["plan"]["api"] is False)
            persisted = json.loads((root / ".projectmind/knowledge.json").read_text())
            self.assertEqual(persisted["schema_version"], 1)

    def test_convention_profile_and_duplicate_functions_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            body = """def original(a):
    one = a + 1
    two = one * 2
    three = two - 3
    four = three / 4
    five = four + 5
    return five
"""
            (root / "pkg" / "old.py").write_text(body, encoding="utf-8")
            (root / "pkg" / "new.py").write_text(body.replace("original", "duplicate"), encoding="utf-8")
            (root / "pkg" / "api.py").write_text("@get('/x')\ndef route():\n    return {'result': 1}\n", encoding="utf-8")
            knowledge = scan_repository(root)
            knowledge["conventions"]["response_envelopes"] = {"data,error": 3}
            knowledge["conventions"]["dominant_response_envelope"] = {"value": "data,error", "count": 3, "total": 3, "share": 1.0}
            drift = convention_drift(knowledge, ["pkg/api.py"])
            self.assertEqual(drift[0]["kind"], "response_format_drift")
            duplicates = duplicate_functions(root, ["pkg/new.py"])
            self.assertEqual(duplicates["findings"][0]["duplicate_of"]["function"], "original")

    def test_convention_dominance_threshold_pins_and_call_style_routes(self):
        profile = _conventions({
            "a": {"routes": [{"returned_keys": ["data", "error"]}], "raises": ["ApiError"]},
            "b": {"routes": [{"returned_keys": ["data", "error"]}], "raises": ["ApiError"]},
            "c": {"routes": [{"returned_keys": ["data", "error"]}], "raises": ["ApiError"]},
            "d": {"routes": [{"returned_keys": ["result"]}], "raises": ["ValueError"]},
            "e": {"routes": [{"returned_keys": ["result"]}], "raises": ["ValueError"]},
        })
        self.assertEqual(profile["dominant_response_envelope"]["value"], "data,error")
        self.assertEqual(profile["dominant_response_envelope"]["share"], .6)
        self.assertIsNone(_conventions({"a": {"routes": [{"returned_keys": ["data"]}], "raises": []}})["dominant_response_envelope"])
        knowledge = {"conventions": profile, "pins": [{"key": "response_envelope_keys", "value": ["result"]}],
                     "files": {"api.py": _scan_python("api.py", "def handler():\n    return {'data': 1, 'error': None}\napp.get('/x', handler)\n")}}
        routes = knowledge["files"]["api.py"]["routes"]
        self.assertEqual(routes[0]["path"], "/x")
        self.assertEqual(routes[0]["returned_keys"], ["data", "error"])
        drift = convention_drift(knowledge, ["api.py"])
        self.assertEqual(drift[0]["kind"], "response_format_drift")
        self.assertTrue(drift[0]["pinned"])

    def test_javascript_scan_and_stryker_report_honest_optional_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "web.js").write_text("export function save() {}", encoding="utf-8")
            record = scan_repository(root)
            if "web.js" in record["not_extracted"]:
                self.assertIn("tree-sitter", record["not_extracted"]["web.js"])
            else:
                self.assertEqual(record["files"]["web.js"]["parser"], "tree-sitter")
            with mock.patch("projectmind.js_adapters.shutil.which", return_value=None):
                result = run_stryker(root, ["web.js"])
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["reason"], "Stryker CLI is not installed")


if __name__ == "__main__":
    unittest.main()
