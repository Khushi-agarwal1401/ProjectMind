import json
import tempfile
import unittest
from pathlib import Path

from projectmind.cli import _write_report
from projectmind.review import evidence_backed, review_queue


class ReviewReportTests(unittest.TestCase):
    def test_evidence_backed_ratio_and_review_queue_are_deterministic(self):
        report = {"changed_lines": {"src/a.py": [1, 2, 3]},
                  "tests": {"tests": {"tests.test_a::test_new": {"classification": "discriminating"},
                                       "tests.test_b::test_old": {"classification": "non_discriminating"}},
                            "coverage_by_test": {"tests/test_a.py": [{"file": "src/a.py", "lines": [1, 2]}],
                                                  "tests/test_b.py": [{"file": "src/a.py", "lines": [3]}]},
                            "regressions": ["tests.test_a::test_previous"]},
                  "mutation": {"survivors": [{"file": "src/a.py", "line": 2}]},
                  "criteria": {"AC-1": {"status": "unproven"}},
                  "flags": [{"kind": "SEC-1", "severity": "high", "explanation": "dynamic evaluation"}]}
        measured = evidence_backed(report)
        self.assertAlmostEqual(measured["ratio"], 1 / 3)
        self.assertEqual(measured["lines"], [{"file": "src/a.py", "line": 1}])
        report["evidence_backed"] = measured
        first = review_queue(report)
        second = review_queue(report)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["score"], 6)

    def test_report_writes_json_markdown_and_self_contained_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = {"trust_grade": "Low", "gate": {"verdict": "REVIEW"}, "evidence_backed": {"ratio": 0.5},
                      "review_queue": [], "flags": [], "explanations": {}, "limits": ["Heuristic"]}
            _write_report(Path(tmp), report)
            self.assertEqual(json.loads((Path(tmp) / "report.json").read_text()), report)
            self.assertIn("Evidence-backed changed lines: 50.0%", (Path(tmp) / "report.md").read_text())
            page = (Path(tmp) / "report.html").read_text()
            self.assertIn("prefers-color-scheme", page)
            self.assertNotIn("<script src=", page)
            self.assertIn("Full report, findings, and explanations", page)

    def test_report_artifacts_are_deterministic_for_identical_evidence(self):
        report = {"trust_grade": "Medium", "gate": {"verdict": "REVIEW", "reasons": ["trust grade is Medium"]},
                  "evidence_backed": {"ratio": .5, "lines": [], "needs_human_eyes": []}, "review_queue": [], "flags": [],
                  "explanations": {"Medium": {"meaning": "Some evidence."}}, "limits": ["Line coverage only."],
                  "impact": {"modules": ["pkg.core"], "tests": ["tests/test_core.py"], "routes": []}}
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            _write_report(Path(first), report)
            _write_report(Path(second), report)
            for name in ("report.json", "report.md", "report.html"):
                self.assertEqual((Path(first) / name).read_bytes(), (Path(second) / name).read_bytes())

    def test_review_queue_includes_all_required_risk_classes(self):
        report = {"trust_grade": "Broken", "changed_lines": {"src/a.py": [1, 2]},
                  "tests": {"tests": {}, "coverage_by_test": {}, "regressions": ["test_old"]},
                  "mutation": {"survivors": [{"file": "src/a.py", "line": 2}]},
                  "criteria": {"AC-1": {"status": "unproven"}, "AC-2": {"status": "broken"}, "AC-3": {"status": "weakly_proven"}},
                  "flags": [{"kind": "behavior_changed", "severity": "medium", "explanation": "old behavior changed"}],
                  "adversarial_findings": [{"summary": "input replay finding"}],
                  "integrity": {"notes": ["large_change: more than 400 changed executable lines"]},
                  "evidence_backed": {"needs_human_eyes": [{"file": "src/a.py", "line": 1, "reasons": ["not reached by a discriminating test"]},
                                                               {"file": "src/a.py", "line": 2, "reasons": ["a mutant survived on this line"]}]}}
        scores = {item["score"] for item in review_queue(report)}
        self.assertTrue({2, 3, 4, 5, 6} <= scores)
        self.assertLessEqual(len(review_queue(report)), 15)


if __name__ == "__main__":
    unittest.main()
