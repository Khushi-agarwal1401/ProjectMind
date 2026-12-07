import unittest

from projectmind.contracts import completeness, edge_case_suggestions, suggested_questions


class ContractTests(unittest.TestCase):
    def test_completeness_reports_required_fields_and_warnings(self):
        result = completeness({"why": "", "criteria": [], "allowed_paths": [], "open_questions": ["Who?"], "preserve": [], "out_of_scope": []})
        self.assertFalse(result["valid"])
        self.assertEqual(len(result["errors"]), 4)
        self.assertTrue(any(x.startswith("CC-4") for x in result["warnings"]))

    def test_unsafe_paths_and_duplicate_ids(self):
        result = completeness({"why": "why", "criteria": [{"id": "A", "text": "returns 5", "steps": ["call"]}, {"id": "A", "text": "returns 6", "steps": ["call"]}], "allowed_paths": ["../outside"], "out_of_scope": ["x"], "open_questions": []})
        self.assertFalse(result["valid"])
        self.assertTrue(any(x.startswith("CC-3") for x in result["errors"]))
        self.assertTrue(any(x.startswith("CC-6 unsafe") for x in result["errors"]))

    def test_suggestions_are_deterministic(self):
        questions = suggested_questions("Cancel membership", "Payment plan", [])
        self.assertTrue(any("Who can cancel" in q for q in questions))
        self.assertIn("unicode", edge_case_suggestions())


if __name__ == "__main__":
    unittest.main()
