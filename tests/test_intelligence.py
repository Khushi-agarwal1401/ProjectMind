import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from projectmind.intelligence import _conventions, _scan_python, analyze_impact, convention_drift, duplicate_functions, scan_repository
from projectmind.js_adapters import run_stryker


class IntelligenceTests(unittest.TestCase):
    def test_duplicate_and_convention_detector_precision_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root.mkdir(exist_ok=True)
            body = "def {name}(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    d = c / 4\n    e = d + 5\n    f = e * 6\n    return f\n"
            changed = []
            for index in range(5):
                base = root / f"old{index}.py"
                clone = root / f"clone{index}.py"
                base.write_text(body.format(name=f"original{index}"), encoding="utf-8")
                clone.write_text(body.format(name=f"copy{index}"), encoding="utf-8")
                changed.append(clone.name)
            traps = {
                "trap0.py": "def f(x):\n    a=x==1\n    b=a and x>2\n    c=b or x<3\n    d=not c\n    e=d is True\n    f=e != False\n    return f\n",
                "trap1.py": "def f(x):\n    a=x+1\n    b=a-2\n    c=b*3\n    d=c/4\n    e=d**5\n    f=e//6\n    return f\n",
                "trap2.py": "def f(x):\n    a=[]\n    for i in range(x):\n        a.append(i)\n    b=len(a)\n    c=sum(a)\n    d=max(a or [0])\n    e=min(a or [0])\n    return b+c+d+e\n",
                "trap3.py": "def f(x):\n    a=0\n    while x>0:\n        a+=x\n        x-=1\n    b=a+1\n    c=b+2\n    d=c+3\n    e=d+4\n    return e\n",
                "trap4.py": "def f(x):\n    try:\n        a=int(x)\n    except ValueError:\n        a=0\n    b=a+1\n    c=b+2\n    d=c+3\n    e=d+4\n    return e\n",
            }
            for filename, source in traps.items():
                (root / filename).write_text(source, encoding="utf-8")
                changed.append(filename)
            findings = duplicate_functions(root, changed)["findings"]
            detected_clones = {item["file"] for item in findings if item["file"].startswith("clone")}
            false_positives = {item["file"] for item in findings if item["file"].startswith("trap")}
            self.assertEqual(len(detected_clones), 5)
            self.assertEqual(false_positives, set())

        profile = {"conventions": {"dominant_response_envelope": {"value": "data,error", "count": 8, "total": 8, "share": 1.0},
                                    "dominant_error_style": {"value": "ApiError", "count": 8, "total": 8, "share": 1.0}},
                   "pins": [], "files": {}}
        changed_paths = []
        for index in range(5):
            path = f"route{index}.py"
            changed_paths.append(path)
            profile["files"][path] = {"routes": [{"path": f"/route{index}", "returned_keys": ["result"]}], "raises": ["ValueError"]}
        detected = convention_drift(profile, changed_paths)
        self.assertEqual(len(detected), 10)
        traps = {"files": {f"trap{index}.py": {"routes": [{"path": "/safe", "returned_keys": ["data", "error"]}], "raises": ["ApiError"]}
                          for index in range(5)}, "conventions": profile["conventions"], "pins": []}
        rejected = convention_drift(traps, list(traps["files"]))
        self.assertEqual(rejected, [])
        print("duplicate detector fixture precision: 5/5 duplicates detected; 5/5 traps rejected")
        print("convention detector fixture precision: 5/5 drifts detected; 5/5 traps rejected")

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

    def test_newer_knowledge_schema_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".projectmind").mkdir()
            (root / ".projectmind" / "knowledge.json").write_text('{"schema_version": 99}')
            with self.assertRaisesRegex(ValueError, "newer than supported"):
                scan_repository(root)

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
