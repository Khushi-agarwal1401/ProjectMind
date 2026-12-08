import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from projectmind.checks import check_lock_status, contract_digest, generate_checks, lock_checks, validate_steps
from projectmind.verification import compare_behavior_checks


class BehaviorCheckTests(unittest.TestCase):
    def test_validator_requires_action_and_nontrivial_assertion(self):
        self.assertFalse(validate_steps(["expect_text done"]) ["valid"])
        self.assertFalse(validate_steps(["run python -c pass", "expect_stdout_contains ''"]) ["valid"])
        self.assertTrue(validate_steps(["run python -c 'print(7)'", "expect_stdout_contains 7"]) ["valid"])

    def test_web_dsl_accepts_accessible_and_test_id_selectors(self):
        for selector in ('role=button[name="Add to cart"]', "label=Discount", "text=Apply", "testid=discount", "css=#discount"):
            self.assertTrue(validate_steps([f"goto /shop", f"click {selector}", "expect_text Total"])["valid"])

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

    @unittest.skipUnless(__import__("shutil").which("git"), "behavior checks need git")
    def test_locked_cli_check_fails_on_base_and_passes_on_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "marker.txt").write_text("old\n", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "checks@example.invalid"],
                            ["git", "config", "user.name", "ProjectMind Checks"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            (repo / "marker.txt").write_text("new\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-qm", "head"], cwd=repo, check=True, capture_output=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            contract = {"id": "CLI-1", "app": {}, "criteria": [{"id": "AC-1", "steps": [
                "run python3 -c 'from pathlib import Path; print(Path(\"marker.txt\").read_text())'", "expect_stdout_contains new"]}]}
            check_dir = repo / ".projectmind" / "checks" / "CLI-1"
            generated = generate_checks(contract, check_dir)
            lock_checks(contract, check_dir, check_dir / "checks.lock.json", contract_digest(contract))
            evidence = compare_behavior_checks(repo, base, head, contract, check_dir, check_dir / "checks.lock.json", timeout=10, reruns=1)
            self.assertEqual(evidence["criteria"]["AC-1"]["before"], "failed")
            self.assertEqual(evidence["criteria"]["AC-1"]["after"], "passed", evidence["criteria"]["AC-1"])
            self.assertEqual(evidence["criteria"]["AC-1"]["classification"], "discriminating")
            self.assertIn(evidence["criteria"]["AC-1"]["classification"], {"discriminating", "weak_discriminating", "non_discriminating", "broken", "flaky", "unverified"})

    @unittest.skipUnless(__import__("shutil").which("git"), "API behavior checks need git")
    def test_local_app_starts_on_base_and_head_and_api_behavior_distinguishes(self):
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
        except OSError as exc:
            self.skipTest(f"local server sockets unavailable: {type(exc).__name__}")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "marker.txt").write_text("old\n", encoding="utf-8")
            (repo / "server.py").write_text("""from http.server import BaseHTTPRequestHandler, HTTPServer
import json, socketserver, sys
class LocalHTTPServer(HTTPServer):
 def server_bind(self):
  socketserver.TCPServer.server_bind(self)
  self.server_name = '127.0.0.1'
  self.server_port = self.server_address[1]
class Handler(BaseHTTPRequestHandler):
 def log_message(self, format, *args):
  pass
 def do_GET(self):
  if self.path == '/ready': self.send_response(200); self.end_headers(); return
  with open('marker.txt', encoding='utf-8') as handle:
   value = handle.read().strip()
  self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
  self.wfile.write(json.dumps({'value': value}).encode())
LocalHTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()
""", encoding="utf-8")
            for command in (["git", "init", "-q"], ["git", "config", "user.email", "checks@example.invalid"],
                            ["git", "config", "user.name", "ProjectMind Checks"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
                subprocess.run(command, cwd=repo, check=True, capture_output=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            (repo / "marker.txt").write_text("new\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-qm", "head"], cwd=repo, check=True, capture_output=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            contract = {"id": "API-1", "app": {"start": [sys.executable, "server.py", "{port}"], "base_url": "http://127.0.0.1:{port}", "ready_path": "/ready", "env": []},
                        "criteria": [{"id": "AC-1", "steps": ["request GET /value", "expect_status 200", "expect_json value new"]}]}
            check_dir = repo / ".projectmind" / "checks" / "API-1"
            generate_checks(contract, check_dir)
            lock_checks(contract, check_dir, check_dir / "checks.lock.json", contract_digest(contract))
            evidence = compare_behavior_checks(repo, base, head, contract, check_dir, check_dir / "checks.lock.json", timeout=15, reruns=1)
            self.assertEqual(evidence["criteria"]["AC-1"]["classification"], "discriminating", evidence)
            self.assertEqual(evidence["criteria"]["AC-1"]["before"], "failed")
            self.assertEqual(evidence["criteria"]["AC-1"]["after"], "passed")


if __name__ == "__main__":
    unittest.main()
