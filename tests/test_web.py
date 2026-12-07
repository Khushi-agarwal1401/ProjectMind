import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
