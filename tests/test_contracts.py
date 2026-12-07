import unittest
import tomllib

from projectmind.contracts import completeness, dump_contract, edge_case_suggestions, suggested_questions


class ContractTests(unittest.TestCase):
    def test_completeness_reports_required_fields_and_warnings(self):
        result = completeness({"why": "", "criteria": [], "allowed_paths": [], "open_questions": ["Who?"], "preserve": [], "out_of_scope": []})
        self.assertFalse(result["valid"])
        self.assertEqual(len(result["errors"]), 3)
        self.assertTrue(any(x.startswith("CC-4") for x in result["warnings"]))
        self.assertTrue(any(x.startswith("CC-8") for x in result["warnings"]))

    def test_unsafe_paths_and_duplicate_ids(self):
        result = completeness({"why": "why", "criteria": [{"id": "A", "text": "returns 5", "steps": ["call"]}, {"id": "A", "text": "returns 6", "steps": ["call"]}], "allowed_paths": ["../outside"], "out_of_scope": ["x"], "open_questions": []})
        self.assertFalse(result["valid"])
        self.assertTrue(any(x.startswith("CC-3") for x in result["errors"]))
        self.assertTrue(any(x.startswith("CC-6 unsafe") for x in result["errors"]))

    def test_cc9_and_cc10_warnings_are_specific(self):
        result = completeness({"why": "Implement the change", "criteria": [{"id": "AC-1", "text": "Feature works properly"}],
                               "allowed_paths": ["src"], "out_of_scope": ["billing"], "open_questions": []})
        self.assertTrue(any(x.startswith("CC-9 AC-1") for x in result["warnings"]))
        self.assertTrue(any(x.startswith("CC-10 AC-1") for x in result["warnings"]))

    def test_open_questions_warn_during_review_and_block_start_or_approval(self):
        contract = {"why": "Use the new export format", "criteria": [{"id": "AC-1", "text": "returns CSV rows", "steps": ["run export", "expect_stdout_contains row"]}],
                    "allowed_paths": ["src"], "open_questions": ["How should an empty export behave?"]}
        self.assertTrue(completeness(contract)["valid"])
        self.assertTrue(any(item.startswith("CC-8") for item in completeness(contract)["warnings"]))
        start_result = completeness(contract, require_resolved_questions=True)
        self.assertFalse(start_result["valid"])
        self.assertTrue(any(item.startswith("CC-8") for item in start_result["errors"]))

    def test_contract_toml_round_trip_including_step_tables(self):
        contract = {"schema_version": 1, "id": "CHG-1", "why": "Test the change", "allowed_paths": ["src"],
                    "app": {"start": "python app.py", "base_url": "http://127.0.0.1:8000", "env": ["PORT"]},
                    "conventions": {"error_classes": ["ValueError"]},
                    "criteria": [{"id": "AC-1", "kind": "behavior", "text": "returns 3", "steps": [{"command": "expect_text", "value": "3"}]}]}
        self.assertEqual(tomllib.loads(dump_contract(contract)), contract)

    def test_suggestions_are_deterministic(self):
        questions = suggested_questions("Cancel membership", "Payment plan", [])
        self.assertTrue(any("Who can cancel" in q for q in questions))
        self.assertTrue(any("duplicate charges" in q for q in suggested_questions("Payment", "", [])))
        self.assertTrue(any("two users" in q for q in suggested_questions("Concurrency", "", [])))
        self.assertIn("unicode", edge_case_suggestions())


if __name__ == "__main__":
    unittest.main()
