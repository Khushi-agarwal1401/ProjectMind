import unittest

from projectmind.claims import analyze_claims, reliability_ledger


class ClaimLedgerTests(unittest.TestCase):
    def test_claims_are_compared_to_report_measurements(self):
        report = {"tests": {"head": {"status": "failed"}}, "changed_files": ["src/a.py", "docs/notes.txt"],
                  "contract": {"allowed_paths": ["src"]}, "criteria": {"AC-1": {"status": "proven", "text": "users receive exact balance"}}}
        result = analyze_claims("Tests pass.\nNo other files changed.\nFixed AC-1.\nAll callers updated.", report)
        by_category = {item["category"]: item["status"] for item in result["claims"]}
        self.assertEqual(by_category["tests_pass"], "contradicted")
        self.assertEqual(by_category["no_other_files_changed"], "contradicted")
        self.assertEqual(by_category["fixed_behavior"], "supported")
        self.assertEqual(by_category["all_callers_updated"], "unverifiable")

    def test_reliability_ledger_aggregates_claims_flags_and_trends(self):
        reports = [{"repo": "sample", "agent": "one", "run_id": "1", "created_at": "1", "gate": {"verdict": "REVIEW"},
                    "claims": {"claims": [{"category": "tests_pass", "status": "contradicted"}]}, "flags": [{"kind": "SEC-1"}],
                    "accountability": {"ratio": 0.8}, "evidence_backed": {"ratio": 0.5}},
                   {"repo": "sample", "agent": "one", "run_id": "2", "created_at": "2", "gate": {"verdict": "PASS"}}]
        entry = reliability_ledger(reports)["entries"][0]
        self.assertEqual(entry["claims"]["overclaim_rate"], 1.0)
        self.assertEqual(entry["first_pass_gate"], "REVIEW")
        self.assertEqual(entry["flags_per_change"]["counts"], {"SEC-1": 1})
        self.assertEqual(len(entry["gate_trend"]), 2)


if __name__ == "__main__":
    unittest.main()
