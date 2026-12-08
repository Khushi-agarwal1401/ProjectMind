import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from projectmind.cli import main


@unittest.skipUnless(__import__("shutil").which("git"), "CI command smoke needs git")
class CiCommandTests(unittest.TestCase):
    def test_ci_returns_nonzero_when_evidence_gate_does_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "ci@example.invalid"],
                            ["git", "config", "user.name", "ProjectMind CI"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    with patch.dict(os.environ, {"PROJECTMIND_CONFIG_DIR": str(repo / "user-config")}):
                        code = main(["ci", "--base", "HEAD", "--head", "HEAD", "--max-mutants", "0"])
                self.assertEqual(code, 1)
                self.assertFalse(__import__("json").loads(output.getvalue())["passed"])
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
