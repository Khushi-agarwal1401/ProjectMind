"""Local-first versioned REST API; data access always includes workspace scope."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
import uuid
import json
import html
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

try:
    from fastapi import FastAPI, Header, Request
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
    from pydantic import BaseModel, Field
    from starlette.exceptions import HTTPException as StarletteHTTPException
except ImportError as exc:  # pragma: no cover - environment-dependent optional feature
    raise RuntimeError("The ProjectMind web API requires FastAPI. Install projectmind[web] and retry.") from exc


ROLES = {"Owner": 5, "Admin": 4, "Member": 3, "Reviewer": 2, "Agent": 1}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrate()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def migrate(self):
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            files = sorted((Path(__file__).parent / "migrations").glob("[0-9][0-9][0-9].sql"))
            current = db.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]
            latest = max((int(file.name.split(".", 1)[0]) for file in files), default=0)
            if current > latest:
                raise RuntimeError(f"Database schema {current} is newer than this ProjectMind version supports ({latest}); upgrade ProjectMind.")
            for file in files:
                version = int(file.name.split(".", 1)[0])
                if db.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
                    continue
                db.executescript(file.read_text(encoding="utf-8"))
                db.execute("INSERT INTO schema_migrations(version,applied_at) VALUES(?,?)", (version, _now()))

    def create_workspace(self, name: str, workspace_id: str | None = None) -> str:
        ident = workspace_id or str(uuid.uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)", (ident, name, _now()))
        return ident

    def issue_token(self, workspace_id: str, role: str = "Member") -> str:
        if role not in ROLES:
            raise ValueError("Unknown workspace role")
        raw, ident = secrets.token_urlsafe(32), str(uuid.uuid4())
        token_hash = hashlib.sha256(raw.encode()).hexdigest()
        with self.connect() as db:
            db.execute("INSERT INTO api_tokens(id,workspace_id,token_hash,role,created_at) VALUES(?,?,?,?,?)",
                       (ident, workspace_id, token_hash, role, _now()))
        return raw


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    repository_path: str = Field(min_length=1, max_length=2048)


class ContractInput(BaseModel):
    content: dict[str, Any]


class BehaviorInput(BaseModel):
    project_id: str
    text: str = Field(min_length=1, max_length=2000)


SCREENS = (
    ("connect", "Connect project", "Connect a local repository path to a workspace."),
    ("projects", "Projects", "Browse connected projects in this workspace."),
    ("contract", "New feature contract", "Write or import the intent and observable behaviors."),
    ("review", "Behavior review", "Review behaviors and contract approval state."),
    ("checks", "Checks", "Inspect generated checks and their lock status."),
    ("setup", "Run setup", "Choose a project and start a verification run from the CLI."),
    ("report", "Verification report", "Review the latest stored gate, grade, and evidence summary."),
    ("evidence", "Behavior detail", "Inspect behavior status and linked check evidence."),
    ("history", "Run history", "Compare stored verification runs."),
    ("ledger", "Reliability ledger", "Review claim and verification trends."),
    ("settings", "Settings and integrations", "Configure local preferences and integration status."),
    ("team", "Team and roles", "Review workspace roles and access boundaries."),
    ("ci", "CI setup", "Set up the ProjectMind GitHub Action and CI workflow."),
)


def _screen_html(screen: str, workspace: str, project_id: str | None, body: str) -> str:
    nav = "".join(f'<a href="/screens/{slug}"{ " aria-current=page" if slug == screen else ""}>{html.escape(label)}</a>' for slug, label, _ in SCREENS)
    _, title, description = next(item for item in SCREENS if item[0] == screen)
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} · ProjectMind</title><link rel=stylesheet href=/static/tokens.css>"
            f"<body><a class=skip href=#main>Skip to content</a><header><a class=brand href=/screens/projects>ProjectMind</a><span>{html.escape(workspace)}</span></header>"
            f"<div class=layout><nav aria-label='Main navigation'>{nav}</nav><main id=main><p class=eyebrow>WORKSPACE</p><h1>{html.escape(title)}</h1>"
            f"<p class=lede>{html.escape(description)}</p>{body}<p id=status role=status aria-live=polite>Ready. Workspace data is stored locally.</p></main></div>"
            "<script>document.querySelectorAll('form[data-api]').forEach(f=>f.addEventListener('submit',async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(f));if(f.dataset.api==='/api/v1/contracts'){d.content={project_id:d.project_id,id:'WEB-DRAFT',title:d.title,why:d.why,criteria:[{id:'AC-1',text:d.behavior,steps:[]}],schema_version:1}}const s=document.querySelector('#status');s.textContent='Saving…';try{const r=await fetch(f.dataset.api,{method:f.dataset.method||'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Request failed');s.textContent='Saved';location.reload()}catch(x){s.textContent=x.message+' Retry or inspect the API error.'}}));document.querySelectorAll('[data-approve]').forEach(b=>b.addEventListener('click',async()=>{const s=document.querySelector('#status');s.textContent='Approving…';try{const r=await fetch('/api/v1/behaviors/'+encodeURIComponent(b.dataset.approve)+'/approve',{method:'POST'});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Approval failed');location.reload()}catch(x){s.textContent=x.message+' Retry after checking your role.'}}));</script></body></html>")


def create_app(database: str | Path, *, local_mode: bool = True, requests_per_minute: int = 120) -> FastAPI:
    store = Store(Path(database))
    default_workspace = "local"
    with store.connect() as db:
        db.execute("INSERT OR IGNORE INTO workspaces(id,name,created_at) VALUES(?,?,?)", (default_workspace, "Local workspace", _now()))
    app = FastAPI(title="ProjectMind local API", version="1.0.0", openapi_url="/api/v1/openapi.json", docs_url="/api/v1/docs")
    app.state.store = store
    app.state.default_workspace = default_workspace
    rate_lock = Lock()
    rate_hits: dict[str, list[float]] = {}

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request.state.request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        key = request.client.host if request.client else "local"
        now = time.monotonic()
        with rate_lock:
            hits = [stamp for stamp in rate_hits.get(key, []) if now - stamp < 60]
            if len(hits) >= requests_per_minute:
                return JSONResponse(status_code=429, content={"error": {"code": "rate_limited", "message": "Request rate limit reached.", "details": {"request_id": request.state.request_id}}})
            hits.append(now)
            rate_hits[key] = hits
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        details = [{"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "Request data did not pass validation.", "details": details}, "request_id": request.state.request_id})

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}, "request_id": request.state.request_id})

    @app.exception_handler(StarletteHTTPException)
    async def not_found(request: Request, exc):
        if exc.status_code != 404:
            return JSONResponse(status_code=exc.status_code, content={"error": {"code": "http_error", "message": "The request could not be completed.", "details": {}}, "request_id": request.state.request_id})
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "The requested resource was not found.", "details": {}}, "request_id": request.state.request_id})

    def actor(request: Request, authorization: str | None) -> dict[str, str]:
        if not authorization:
            if local_mode:
                return {"workspace_id": default_workspace, "role": "Owner", "token_id": "local-owner"}
            raise ApiError(401, "unauthorized", "A bearer token is required.")
        scheme, _, raw = authorization.partition(" ")
        if scheme.lower() != "bearer" or not raw:
            raise ApiError(401, "unauthorized", "Use an Authorization: Bearer token header.")
        token_hash = hashlib.sha256(raw.encode()).hexdigest()
        with store.connect() as db:
            row = db.execute("SELECT id,workspace_id,role FROM api_tokens WHERE token_hash=? AND revoked_at IS NULL", (token_hash,)).fetchone()
        if row is None:
            raise ApiError(401, "unauthorized", "Bearer token is invalid or revoked.")
        return dict(row)

    def require(actor_row: dict[str, str], roles: set[str]):
        if actor_row["role"] not in roles:
            raise ApiError(403, "forbidden", "This role cannot perform that action.")

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "The request failed unexpectedly.", "details": {}}, "request_id": request.state.request_id})

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok", "database": "sqlite-local"}

    @app.get("/api/v1/projects")
    def list_projects(request: Request, authorization: str | None = Header(default=None), limit: int = 50, offset: int = 0):
        who = actor(request, authorization)
        if limit < 1 or limit > 100 or offset < 0:
            raise ApiError(422, "validation_error", "limit must be 1..100 and offset must be nonnegative.")
        with store.connect() as db:
            rows = db.execute("SELECT id,name,repository_path,created_at FROM projects WHERE workspace_id=? ORDER BY created_at,id LIMIT ? OFFSET ?",
                              (who["workspace_id"], limit, offset)).fetchall()
        return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}

    @app.post("/api/v1/projects", status_code=201)
    def create_project(body: ProjectInput, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        ident = str(uuid.uuid4())
        with store.connect() as db:
            db.execute("INSERT INTO projects(id,workspace_id,name,repository_path,created_at) VALUES(?,?,?,?,?)",
                       (ident, who["workspace_id"], body.name, body.repository_path, _now()))
        return {"id": ident, "name": body.name, "repository_path": body.repository_path}

    @app.get("/api/v1/projects/{project_id}")
    def get_project(project_id: str, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        with store.connect() as db:
            row = db.execute("SELECT id,name,repository_path,created_at FROM projects WHERE id=? AND workspace_id=?",
                             (project_id, who["workspace_id"])).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "Project was not found in this workspace.")
        return dict(row)

    @app.delete("/api/v1/projects/{project_id}", status_code=204)
    def delete_project(project_id: str, request: Request, authorization: str | None = Header(default=None), confirm: str | None = Header(default=None, alias="X-Confirm-Delete")):
        who = actor(request, authorization)
        require(who, {"Owner"})
        if confirm != "yes":
            raise ApiError(409, "confirmation_required", "Send X-Confirm-Delete: yes to confirm project deletion.")
        with store.connect() as db:
            row = db.execute("SELECT id FROM projects WHERE id=? AND workspace_id=?", (project_id, who["workspace_id"])).fetchone()
            if row is None:
                raise ApiError(404, "not_found", "Project was not found in this workspace.")
            db.execute("DELETE FROM projects WHERE id=? AND workspace_id=?", (project_id, who["workspace_id"]))
            db.execute("INSERT INTO audit_log(workspace_id,actor_token_id,action,object_id,created_at) VALUES(?,?,?,?,?)",
                       (who["workspace_id"], who["token_id"], "project.delete", project_id, _now()))
        return JSONResponse(status_code=204, content=None)

    def scoped_project(db, project_id: str, workspace_id: str):
        row = db.execute("SELECT id FROM projects WHERE id=? AND workspace_id=?", (project_id, workspace_id)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "Project was not found in this workspace.")
        return row

    @app.get("/api/v1/contracts")
    def list_contracts(request: Request, authorization: str | None = Header(default=None), project_id: str | None = None,
                       limit: int = 50, offset: int = 0):
        who = actor(request, authorization)
        if not 1 <= limit <= 100 or offset < 0:
            raise ApiError(422, "validation_error", "limit must be 1..100 and offset must be nonnegative.")
        with store.connect() as db:
            if project_id:
                scoped_project(db, project_id, who["workspace_id"])
                rows = db.execute("SELECT * FROM contracts WHERE workspace_id=? AND project_id=? ORDER BY version DESC LIMIT ? OFFSET ?",
                                  (who["workspace_id"], project_id, limit, offset)).fetchall()
            else:
                rows = db.execute("SELECT * FROM contracts WHERE workspace_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                                  (who["workspace_id"], limit, offset)).fetchall()
        return {"items": [{**dict(row), "content": json.loads(row["content_json"])} for row in rows], "limit": limit, "offset": offset}

    @app.post("/api/v1/contracts", status_code=201)
    def create_contract(body: ContractInput, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        content = body.content
        project_id = content.get("project_id")
        if not isinstance(project_id, str):
            raise ApiError(422, "validation_error", "Contract content must include a project_id.")
        encoded = json.dumps(content, sort_keys=True, separators=(",", ":"))
        digest, ident, created = hashlib.sha256(encoded.encode()).hexdigest(), str(uuid.uuid4()), _now()
        with store.connect() as db:
            scoped_project(db, project_id, who["workspace_id"])
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM contracts WHERE project_id=?", (project_id,)).fetchone()[0]
            db.execute("INSERT INTO contracts(id,workspace_id,project_id,version,contract_hash,content_json,created_at) VALUES(?,?,?,?,?,?,?)",
                       (ident, who["workspace_id"], project_id, version, digest, encoded, created))
        return {"id": ident, "project_id": project_id, "version": version, "contract_hash": digest, "created_at": created}

    @app.get("/api/v1/behaviors")
    def list_behaviors(request: Request, authorization: str | None = Header(default=None), project_id: str | None = None):
        who = actor(request, authorization)
        with store.connect() as db:
            if project_id:
                scoped_project(db, project_id, who["workspace_id"])
                rows = db.execute("SELECT * FROM behaviors WHERE workspace_id=? AND project_id=? ORDER BY created_at", (who["workspace_id"], project_id)).fetchall()
            else:
                rows = db.execute("SELECT * FROM behaviors WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
        return {"items": [dict(row) for row in rows]}

    @app.post("/api/v1/behaviors", status_code=201)
    def create_behavior(body: BehaviorInput, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        ident, created = str(uuid.uuid4()), _now()
        with store.connect() as db:
            scoped_project(db, body.project_id, who["workspace_id"])
            db.execute("INSERT INTO behaviors(id,workspace_id,project_id,text,status,created_at) VALUES(?,?,?,?,?,?)",
                       (ident, who["workspace_id"], body.project_id, body.text, "draft", created))
        return {"id": ident, "project_id": body.project_id, "text": body.text, "status": "draft", "created_at": created}

    @app.post("/api/v1/behaviors/{behavior_id}/approve")
    def approve_behavior(behavior_id: str, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        with store.connect() as db:
            row = db.execute("SELECT id,project_id FROM behaviors WHERE id=? AND workspace_id=?", (behavior_id, who["workspace_id"])).fetchone()
            if row is None:
                raise ApiError(404, "not_found", "Behavior was not found in this workspace.")
            db.execute("UPDATE behaviors SET status='approved' WHERE id=?", (behavior_id,))
            db.execute("INSERT INTO audit_log(workspace_id,actor_token_id,action,object_id,created_at) VALUES(?,?,?,?,?)",
                       (who["workspace_id"], who["token_id"], "behavior.approve", behavior_id, _now()))
        return {"id": behavior_id, "status": "approved"}

    @app.get("/api/v1/runs")
    def list_runs(request: Request, authorization: str | None = Header(default=None), project_id: str | None = None,
                  limit: int = 50, offset: int = 0):
        who = actor(request, authorization)
        if not 1 <= limit <= 100 or offset < 0:
            raise ApiError(422, "validation_error", "limit must be 1..100 and offset must be nonnegative.")
        with store.connect() as db:
            if project_id:
                scoped_project(db, project_id, who["workspace_id"])
                rows = db.execute("SELECT * FROM runs WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                                  (who["workspace_id"], project_id, limit, offset)).fetchall()
            else:
                rows = db.execute("SELECT * FROM runs WHERE workspace_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                                  (who["workspace_id"], limit, offset)).fetchall()
        return {"items": [{**dict(row), "report": json.loads(row["report_json"]) if row["report_json"] else None} for row in rows], "limit": limit, "offset": offset}

    @app.get("/static/tokens.css", include_in_schema=False)
    def tokens_css():
        css = Path(__file__).parent / "static" / "tokens.css"
        return Response(css.read_text(encoding="utf-8"), media_type="text/css")

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/screens/projects")

    @app.get("/screens/{screen}", response_class=HTMLResponse, include_in_schema=False)
    def screen_page(screen: str, request: Request, authorization: str | None = Header(default=None), project_id: str | None = None):
        if screen not in {slug for slug, _, _ in SCREENS}:
            raise ApiError(404, "not_found", "Screen was not found.")
        who = actor(request, authorization)
        with store.connect() as db:
            projects = db.execute("SELECT id,name,repository_path FROM projects WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
            behaviors = db.execute("SELECT id,text,status,project_id FROM behaviors WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
            contracts = db.execute("SELECT id,project_id,version,content_json FROM contracts WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
            runs = db.execute("SELECT id,status,report_json,created_at FROM runs WHERE workspace_id=? ORDER BY created_at DESC LIMIT 20", (who["workspace_id"],)).fetchall()
        project_options = "".join(f'<option value="{html.escape(row["id"])}">{html.escape(row["name"])}</option>' for row in projects)
        selected_project = project_id if project_id else (projects[0]["id"] if projects else "")
        body = ""
        if screen == "connect":
            body = '<section class=card><h2>Connect a repository</h2><form data-api=/api/v1/projects><label for=name>Project name</label><input id=name name=name required maxlength=120><label for=path>Repository path on this machine</label><input id=path name=repository_path required><button>Connect project</button></form><p class=muted>Paths stay in this local workspace database.</p></section>'
        elif screen == "projects":
            rows = "".join(f'<tr><td>{html.escape(row["name"])}</td><td><code>{html.escape(row["repository_path"])}</code></td><td>{html.escape(row["id"])}</td></tr>' for row in projects)
            body = f'<section class=card><h2>Connected projects</h2>{"<table><thead><tr><th>Name</th><th>Repository</th><th>Project ID</th></tr></thead><tbody>"+rows+"</tbody></table>" if rows else "<p class=empty>No projects connected yet. Add one to begin.</p>"}<a href=/screens/connect>Connect a project</a></section>'
        elif screen == "contract":
            body = f'<section class=card><h2>Draft a contract</h2><form data-api=/api/v1/contracts><label for=project_id>Project</label><select id=project_id name=project_id required>{project_options}</select><label for=title>Feature title</label><input id=title name=title required><label for=why>Why this change matters</label><textarea id=why name=why required></textarea><label for=behavior>First observable behavior</label><textarea id=behavior name=behavior required></textarea><button>Create draft contract</button></form><p class=muted>Contracts are versioned when saved. Review behavior and explicitly approve before checks.</p></section>'
        elif screen == "review":
            entries = "".join(f'<li>{html.escape(row["text"])} <span class=state>{html.escape(row["status"])}</span> <button type=button data-approve="{html.escape(row["id"])}">Approve behavior</button></li>' for row in behaviors)
            body = f'<section class=card><h2>Behaviors</h2><ul>{entries}</ul>{"" if entries else "<p class=empty>No behaviors yet. Add one in New feature contract.</p>"}</section><section class=card><h2>Add behavior</h2><form data-api=/api/v1/behaviors><label for=project_id>Project</label><select id=project_id name=project_id>{project_options}</select><label for=text>Observable result</label><textarea id=text name=text required></textarea><button>Save behavior</button></form></section>'
        elif screen == "checks":
            body = '<section class=card><h2>Check status</h2><p class=empty>Checks generated and locked by the CLI are stored in .projectmind/checks. This workspace screen will show database-backed check records when they are added.</p><code>projectmind checks generate</code><br><code>projectmind checks lock</code></section>'
        elif screen == "setup":
            body = f'<section class=card><h2>Run verification</h2><label for=run_project>Project</label><select id=run_project>{project_options}</select><p class=state>Repository execution is not started by this web page. In the connected repository, run <code>projectmind verify --yes</code> after reviewing the trust prompt.</p><p class=muted>Run status and reports appear here when a run is stored.</p></section>'
        elif screen == "report":
            item = next((row for row in runs if row["report_json"]), None)
            report = json.loads(item["report_json"]) if item else None
            body = (f'<section class=card><p><strong>{html.escape(str(report.get("trust_grade","Unverified")))} · {html.escape(str((report.get("gate") or {}).get("verdict","Unverified")))}</strong></p><pre>{html.escape(json.dumps(report,indent=2)[:12000])}</pre></section>' if report else '<section class=card><p class=empty>No stored report is available. Run verification in the repository to populate this screen.</p></section>')
        elif screen == "evidence":
            entries = "".join(f'<li>{html.escape(row["text"])} — {html.escape(row["status"])}</li>' for row in behaviors)
            body = f'<section class=card><h2>Behavior evidence</h2><ul>{entries}</ul>{"" if entries else "<p class=empty>No behavior evidence yet.</p>"}</section>'
        elif screen == "history":
            entries = "".join(f'<tr><td>{html.escape(row["id"])}</td><td>{html.escape(row["status"])}</td><td>{html.escape(row["created_at"])}</td></tr>' for row in runs)
            body = f'<section class=card><h2>Recent runs</h2>{"<table><thead><tr><th>Run ID</th><th>Status</th><th>Created</th></tr></thead><tbody>"+entries+"</tbody></table>" if entries else "<p class=empty>No runs stored yet.</p>"}</section>'
        elif screen == "ledger":
            body = f'<section class=card><h2>Reliability trends</h2><p>{len(runs)} stored run(s), {len(contracts)} contract version(s), {len(behaviors)} behavior(s).</p><p class=muted>The agent ledger CLI summarizes claims from verification reports; no claims are inferred from missing data.</p><code>projectmind ledger</code></section>'
        elif screen == "settings":
            body = '<section class=card><h2>Local settings</h2><p>No telemetry or network access is enabled by the web app. Integration secrets belong in environment variables and are never stored in this database.</p><p class=empty>No workspace preferences are configured. Integration controls are available through the local CLI.</p></section>'
        elif screen == "team":
            body = f'<section class=card><h2>Workspace access</h2><p>Current role: <strong>{html.escape(who["role"])}</strong></p><p class=muted>Workspace-scoped bearer tokens are stored as hashes. Supported roles: Owner, Admin, Member, Reviewer, and Agent.</p></section>'
        elif screen == "ci":
            body = '<section class=card><h2>GitHub Actions</h2><p>Generate a workflow without committing it:</p><pre>projectmind gh-action</pre><p>Or add the composite action in <code>action/action.yml</code> to your workflow.</p></section>'
        page = _screen_html(screen, who["workspace_id"], selected_project, body)
        return HTMLResponse(page)

    return app


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        self.status, self.code, self.message, self.details = status, code, message, details or {}
