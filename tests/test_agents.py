import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from projectmind.agents import CommandAdapter, feedback_for
from projectmind.cli import main, post_github_comment
from projectmind.contracts import write_contract
from projectmind.engine import canonical_json, sha256
from projectmind.mcp_server import read_tools
from projectmind.webhooks import deliver_report_events


class AgentLayerTests(unittest.TestCase):
    def test_command_adapter_uses_argv_and_worktree_and_times_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = CommandAdapter([sys.executable, "-c", "from pathlib import Path; Path('result.txt').write_text('done')"]).run(root, "", 1)
            self.assertEqual(result["status"], "completed")
            self.assertEqual((root / "result.txt").read_text(), "done")
            timeout = CommandAdapter([sys.executable, "-c", "import time; time.sleep(2)"], timeout=1).run(root, "", 1)
            self.assertEqual(timeout["status"], "timed_out")

    def test_feedback_contains_failures_and_evidence(self):
        feedback = feedback_for({"criteria": {"AC-1": {"status": "unproven"}},
                                 "tests": {"regressions": ["test_old"]},
                                 "flags": [{"kind": "scope_drift", "severity": "medium", "file": "src/a.py", "line": 4, "explanation": "outside scope"}],
                                 "review_queue": [], "behavior_evidence_dir": ".projectmind/runs/evidence"})
        for item in ("AC-1", "test_old", "scope_drift", "src/a.py:4", "evidence"):
            self.assertIn(item, feedback)

    @unittest.skipUnless(__import__("shutil").which("git"), "MCP records need git-created test reports")
    def test_mcp_handlers_are_read_only_and_return_project_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / ".projectmind"
            (state / "runs" / "run-1").mkdir(parents=True)
            (state / "contract.toml").write_text('id = "C1"\nwhy = "Need a result"\ncriteria = []\nallowed_paths = ["src"]\n', encoding="utf-8")
            report = {"run_id": "run-1", "created_at": "2026-01-01", "head": "abc", "trust_grade": "Low",
                      "gate": {"verdict": "REVIEW"}, "flags": [{"kind": "SEC-1"}], "criteria": {}}
            (state / "runs" / "run-1" / "report.json").write_text(canonical_json(report), encoding="utf-8")
            before = sorted(str(path.relative_to(root)) for path in root.rglob("*"))
            tools = read_tools(root)
            self.assertEqual(tools["get_contract"]()["id"], "C1")
            self.assertEqual(tools["get_verification_status"]()["gate"]["verdict"], "REVIEW")
            self.assertEqual(tools["get_failure_details"]("run-1")["flags"][0]["kind"], "SEC-1")
            self.assertEqual(tools["list_runs"]()[0]["run_id"], "run-1")
            self.assertEqual(before, sorted(str(path.relative_to(root)) for path in root.rglob("*")))

    def test_gh_action_writes_workflow_without_committing(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            try:
                os.chdir(tmp)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = main(["gh-action"])
                result = json.loads(output.getvalue())
                self.assertEqual(code, 0)
                self.assertFalse(result["committed"])
                workflow = Path(result["workflow"]).read_text(encoding="utf-8")
                self.assertIn("projectmind ci", workflow)
                self.assertIn("pull-requests: write", workflow)
                self.assertEqual(main(["gh-action", "--out", "../outside.yml"]), 2)
            finally:
                os.chdir(previous)

    def test_github_comment_is_skipped_without_ci_context(self):
        self.assertIsNone(post_github_comment({"gate": {}, "trust_grade": "Low"}, {}))

    def test_github_comment_updates_a_marked_comment(self):
        class Response:
            status = 200
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *args): return None
            def read(self): return self.body
        calls = []
        def fake_urlopen(request, timeout):
            calls.append(request)
            return Response(b'[{"id": 12, "body": "<!-- projectmind -->"}]' if len(calls) == 1 else b'{}')
        with mock.patch("projectmind.cli.urlopen", fake_urlopen):
            result = post_github_comment({"gate": {"verdict": "REVIEW"}, "trust_grade": "Low", "review_queue": []},
                                         {"GITHUB_TOKEN": "fake", "GITHUB_REPOSITORY": "owner/repo", "GITHUB_REF": "refs/pull/4/merge"})
        self.assertEqual(result["status"], "updated")
        self.assertEqual(calls[1].get_method(), "PATCH")

    def test_configured_webhooks_read_secret_from_environment_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / ".projectmind"
            target.mkdir()
            (target / "webhooks.json").write_text(json.dumps({"targets": [{"url": "https://hook.invalid", "secret_env": "PM_TEST_HOOK"}]}))
            old_report_dir = target / "runs" / "r1"
            old_report_dir.mkdir(parents=True)
            (old_report_dir / "report.json").write_text(json.dumps({"run_id": "r1", "created_at": "1", "contract": {"id": "c"}, "gate": {"verdict": "REVIEW"}}))
            with mock.patch.dict(os.environ, {"PM_TEST_HOOK": "fake-secret"}), mock.patch(
                    "projectmind.webhooks.deliver_webhook", side_effect=[{"delivered": True}, {"delivered": True}]) as deliver:
                result = deliver_report_events(root, {"run_id": "r2", "contract": {"id": "c"}, "gate": {"verdict": "PASS"}})
            self.assertEqual(result["status"], "complete")
            self.assertEqual(deliver.call_count, 2)
            self.assertEqual([call.args[1] for call in deliver.call_args_list], ["run.completed", "gate.changed"])
            self.assertTrue((target / "webhook-deliveries.json").is_file())

    @unittest.skipUnless(__import__("shutil").which("git"), "loop requires git")
    def test_command_loop_verifies_and_records_isolated_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "value.py").write_text("VALUE = 1\n", encoding="utf-8")
            commands = [["git", "init", "-q"], ["git", "config", "user.email", "loop@example.invalid"],
                        ["git", "config", "user.name", "ProjectMind Loop Test"], ["git", "add", "."], ["git", "commit", "-qm", "base"]]
            for command in commands:
                subprocess.run(command, cwd=root, check=True, capture_output=True)
            contract = {"schema_version": 1, "id": "LOOP-1", "title": "Value", "why": "Callers need value two.",
                        "criteria": [{"id": "AC-1", "text": "VALUE equals 2", "steps": ["run python -c 'print(2)'", "expect_stdout_contains 2"]}],
                        "allowed_paths": ["src"], "preserve": ["module import"], "out_of_scope": ["network"],
                        "edge": ["missing module"], "open_questions": []}
            state = root / ".projectmind"
            write_contract(state / "contract.toml", contract)
            (state / "approved.json").write_text(canonical_json({"contract_hash": sha256(canonical_json(contract).encode())}), encoding="utf-8")
            previous = Path.cwd()
            try:
                os.chdir(root)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    with mock.patch.dict(os.environ, {"PROJECTMIND_CONFIG_DIR": str(root / "user-config")}):
                        code = main(["loop", "--adapter", "command", "--yes", "--iterations", "1", "--agent", "fixture",
                                     "--command", json.dumps([sys.executable, "-c", "from pathlib import Path; Path('src/value.py').write_text('VALUE = 2\\n')"])] )
                record = json.loads(out.getvalue())
                self.assertEqual(code, 0)
                self.assertEqual(record["iterations"][0]["gate"], "REVIEW")
                self.assertTrue(Path(record["record"]).is_file())
                self.assertFalse(Path(record["iterations"][0].get("worktree", "missing")).exists())
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
