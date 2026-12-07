import tempfile
import unittest
from contextlib import closing
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from projectmind.web import Store, create_app
except (ImportError, RuntimeError):
    TestClient = None


@unittest.skipUnless(TestClient, "FastAPI is an optional web dependency")
class WebApiTests(unittest.TestCase):
    def test_project_api_validation_errors_roles_and_workspace_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "web.sqlite3")
            app = create_app(Path(tmp) / "web.sqlite3")
            client = TestClient(app)
            self.assertEqual(client.get("/api/v1/health").json()["status"], "ok")
            self.assertEqual(client.get("/api/v1/openapi.json").status_code, 200)
            created = client.post("/api/v1/projects", json={"name": "demo", "repository_path": "/tmp/demo"})
            self.assertEqual(created.status_code, 201)
            project_id = created.json()["id"]
            self.assertEqual(client.get(f"/api/v1/projects/{project_id}").status_code, 200)
            invalid = client.post("/api/v1/projects", json={"name": "", "repository_path": "/tmp/demo"})
            self.assertEqual(invalid.status_code, 422)
            self.assertEqual(invalid.json()["error"]["code"], "validation_error")
            self.assertIn("request_id", invalid.json())
            missing = client.get("/api/v1/projects/not-a-project")
            self.assertEqual((missing.status_code, missing.json()["error"]["code"]), (404, "not_found"))

            workspace = store.create_workspace("Other")
            member = store.issue_token(workspace, "Member")
            other = TestClient(app, headers={"Authorization": f"Bearer {member}"})
            self.assertEqual(other.get("/api/v1/projects").json()["items"], [])
            self.assertEqual(other.get(f"/api/v1/projects/{project_id}").status_code, 404)
            reviewer_workspace = store.create_workspace("Reviewer")
            reviewer = store.issue_token(reviewer_workspace, "Reviewer")
            read_only = TestClient(app, headers={"Authorization": f"Bearer {reviewer}"})
            denied = read_only.post("/api/v1/projects", json={"name": "no", "repository_path": "/tmp/no"})
            self.assertEqual((denied.status_code, denied.json()["error"]["code"]), (403, "forbidden"))
            agent_workspace = store.create_workspace("Agent")
            agent = store.issue_token(agent_workspace, "Agent")
            agent_client = TestClient(app, headers={"Authorization": f"Bearer {agent}"})
            self.assertEqual(agent_client.get("/api/v1/projects").status_code, 200)
            self.assertEqual(agent_client.post("/api/v1/projects", json={"name": "no", "repository_path": "/tmp/no"}).status_code, 403)

    def test_rate_limit_has_stable_error_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "web.sqlite3", requests_per_minute=1)
            client = TestClient(app)
            self.assertEqual(client.get("/api/v1/health").status_code, 200)
            limited = client.get("/api/v1/health")
            self.assertEqual((limited.status_code, limited.json()["error"]["code"]), (429, "rate_limited"))

    def test_destructive_action_requires_confirmation_and_is_audited(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "web.sqlite3")
            client = TestClient(app)
            project_id = client.post("/api/v1/projects", json={"name": "demo", "repository_path": "/tmp/demo"}).json()["id"]
            self.assertEqual(client.delete(f"/api/v1/projects/{project_id}").status_code, 409)
            self.assertEqual(client.delete(f"/api/v1/projects/{project_id}", headers={"X-Confirm-Delete": "yes"}).status_code, 204)
            with app.state.store.connect() as db:
                row = db.execute("SELECT action,object_id FROM audit_log").fetchone()
            self.assertEqual(tuple(row), ("project.delete", project_id))

    def test_workspace_screens_contract_versions_and_behavior_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "web.sqlite3")
            client = TestClient(app)
            screens = ("connect", "projects", "contract", "review", "checks", "setup", "report", "evidence", "history", "ledger", "settings", "team", "ci")
            for screen in screens:
                response = client.get("/screens/" + screen)
                self.assertEqual(response.status_code, 200, screen)
                self.assertIn("Main navigation", response.text)
                self.assertIn("aria-live=polite", response.text)
                self.assertIn("tokens.css", response.text)
            self.assertEqual(client.get("/static/tokens.css").status_code, 200)
            project = client.post("/api/v1/projects", json={"name": "demo", "repository_path": "/tmp/demo"}).json()
            contract = client.post("/api/v1/contracts", json={"content": {"project_id": project["id"], "title": "Discount", "why": "Customers need a discount.", "criteria": [{"id": "AC-1", "text": "Ten percent off totals ninety."}]}})
            self.assertEqual(contract.status_code, 201)
            self.assertEqual(client.get("/api/v1/contracts").json()["items"][0]["version"], 1)
            behavior = client.get("/api/v1/behaviors").json()["items"][0]
            self.assertEqual(behavior["status"], "draft")
            self.assertEqual(client.post(f"/api/v1/contracts/{contract.json()['id']}/approve").json()["status"], "approved")
            self.assertEqual(client.get("/api/v1/behaviors").json()["items"][0]["status"], "approved")
            check = client.post("/api/v1/checks", json={"project_id": project["id"], "behavior_id": behavior["id"], "content": {"test": "smoke"}})
            self.assertEqual(check.status_code, 201)
            check_id = check.json()["id"]
            self.assertTrue(client.post(f"/api/v1/checks/{check_id}/lock").json()["locked"])
            self.assertTrue(client.get("/api/v1/checks").json()["items"][0]["locked"])

    def test_store_refuses_newer_database_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            import sqlite3
            path = Path(tmp) / "newer.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                db.execute("BEGIN")
                db.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
                db.execute("INSERT INTO schema_migrations VALUES(999,'now')")
                db.commit()
            with self.assertRaisesRegex(RuntimeError, "newer than this ProjectMind version supports"):
                Store(path)

    def test_team_login_uses_scrypt_sessions_and_csrf(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "web.sqlite3", local_mode=False, session_secret="test-secret")
            client = TestClient(app, base_url="https://testserver")
            setup = client.post("/api/v1/auth/setup", json={"email": "owner@example.test", "password": "correct horse battery"})
            self.assertEqual((setup.status_code, setup.json()["role"]), (201, "Owner"))
            with app.state.store.connect() as db:
                password_hash = db.execute("SELECT password_hash FROM users").fetchone()[0]
            self.assertTrue(password_hash.startswith("scrypt$"))
            self.assertNotIn("correct horse battery", password_hash)
            denied = client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "incorrect"})
            self.assertEqual(denied.status_code, 401)
            login = client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "correct horse battery"})
            self.assertEqual(login.status_code, 200)
            csrf = login.json()["csrf_token"]
            self.assertEqual(client.get("/screens/team").status_code, 200)
            no_csrf = client.post("/api/v1/projects", json={"name": "blocked", "repository_path": "/tmp/no"})
            self.assertEqual((no_csrf.status_code, no_csrf.json()["error"]["code"]), (403, "csrf_failed"))
            created = client.post("/api/v1/projects", json={"name": "allowed", "repository_path": "/tmp/yes"}, headers={"X-CSRF-Token": csrf})
            self.assertEqual(created.status_code, 201)
            member = client.post("/api/v1/users", json={"email": "reviewer@example.test", "password": "another secure password", "role": "Reviewer"}, headers={"X-CSRF-Token": csrf})
            self.assertEqual((member.status_code, member.json()["role"]), (201, "Reviewer"))


if __name__ == "__main__":
    unittest.main()
