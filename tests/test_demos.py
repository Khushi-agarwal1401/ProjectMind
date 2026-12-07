import shutil
import tempfile
import unittest
from pathlib import Path

from projectmind.cli import _demo


@unittest.skipUnless(shutil.which("git") and shutil.which("pytest"), "demo integration needs local git and pytest")
class DemoTests(unittest.TestCase):
    def _run(self, name):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        destination = Path(temp.name) / name
        report = _demo(name, destination)
        self.assertTrue((destination / "report.json").is_file())
        self.assertTrue((destination / "report.html").is_file())
        return report

    def test_weak_demo_shows_unproven_criteria_and_never_passes(self):
        report = self._run("weak")
        self.assertEqual(report["criteria"]["AC-1"]["status"], "weakly_proven")
        self.assertEqual(report["criteria"]["AC-2"]["status"], "unproven")
        self.assertEqual(report["gate"]["verdict"], "REVIEW")
        self.assertIn(report["trust_grade"], {"Low", "Unverified"})
        self.assertNotEqual(report["trust_grade"], "High")

    def test_strong_demo_passes_from_measured_evidence(self):
        report = self._run("strong")
        self.assertEqual(report["criteria"]["AC-1"]["status"], "proven")
        self.assertEqual(report["criteria"]["AC-2"]["status"], "proven")
        self.assertEqual(report["trust_grade"], "High")
        self.assertEqual(report["gate"]["verdict"], "PASS")

    def test_drift_demo_blocks_measured_integrity_findings(self):
        report = self._run("drift")
        kinds = {flag["kind"] for flag in report["flags"]}
        self.assertTrue({"SEC-1", "test_weakened", "behavior_changed", "response_format_drift", "duplicate_code", "scope_drift", "new_dependency", "unrequested_public_api"} <= kinds)
        self.assertEqual(report["gate"]["verdict"], "BLOCK")


if __name__ == "__main__":
    unittest.main()
