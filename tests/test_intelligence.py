import json
import tempfile
import unittest
from pathlib import Path

from projectmind.intelligence import analyze_impact, convention_drift, duplicate_functions, scan_repository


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
            drift = convention_drift(knowledge, ["pkg/api.py"])
            self.assertEqual(drift[0]["kind"], "response_format_drift")
            duplicates = duplicate_functions(root, ["pkg/new.py"])
            self.assertEqual(duplicates["findings"][0]["duplicate_of"]["function"], "original")


if __name__ == "__main__":
    unittest.main()
