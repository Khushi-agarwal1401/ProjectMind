import tempfile
import unittest
from pathlib import Path

from projectmind.checks import check_lock_status, generate_checks, lock_checks, validate_steps


class BehaviorCheckTests(unittest.TestCase):
    def test_validator_requires_action_and_nontrivial_assertion(self):
        self.assertFalse(validate_steps(["expect_text done"]) ["valid"])
        self.assertFalse(validate_steps(["run python -c pass", "expect_stdout_contains ''"]) ["valid"])
        self.assertTrue(validate_steps(["run python -c 'print(7)'", "expect_stdout_contains 7"]) ["valid"])

    def test_generated_checks_require_approval_and_lock_detects_tampering(self):
        contract = {"schema_version": 1, "id": "CHG-7", "why": "A command must report its result.",
                    "criteria": [{"id": "AC-1", "text": "command prints seven", "steps": ["run python -c 'print(7)'", "expect_stdout_contains 7"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "checks"
            lock_path = directory / "checks.lock.json"
            generated = generate_checks(contract, directory)
            self.assertTrue(generated["checks"][0]["valid"])
            lock_checks(contract, directory, lock_path, generated["contract_hash"])
            self.assertFalse(check_lock_status(contract, directory, lock_path)["tampered"])
            check = directory / "AC-1.py"
            check.write_text(check.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
            self.assertTrue(check_lock_status(contract, directory, lock_path)["tampered"])
            with self.assertRaisesRegex(ValueError, "changed without a new approved contract"):
                lock_checks(contract, directory, lock_path, generated["contract_hash"])


if __name__ == "__main__":
    unittest.main()
