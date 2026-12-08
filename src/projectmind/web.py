"""Local-first versioned REST API; data access always includes workspace scope."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
import uuid
import json
import html
import hmac
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from importlib.resources import files
from typing import Any

try:
    from fastapi import FastAPI, Header, Request
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
    from pydantic import BaseModel, Field
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from starlette.middleware.sessions import SessionMiddleware
except ImportError as exc:  # pragma: no cover - environment-dependent optional feature
    raise RuntimeError("The ProjectMind web API requires FastAPI. Install with: python -m pip install 'projectmind-cli[web]'.") from exc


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
            migrations = sorted((item for item in files("projectmind").joinpath("migrations").iterdir()
                                if item.name[:3].isdigit() and item.name.endswith(".sql")), key=lambda item: item.name)
            current = db.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]
            latest = max((int(file.name.split(".", 1)[0]) for file in migrations), default=0)
            if current > latest:
                raise RuntimeError(f"Database schema {current} is newer than this ProjectMind version supports ({latest}); upgrade ProjectMind.")
            for file in migrations:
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

    def create_user(self, workspace_id: str, email: str, password: str, role: str = "Member") -> str:
        if role not in ROLES:
            raise ValueError("Unknown workspace role")
        if len(password) < 12:
            raise ValueError("Password must contain at least 12 characters")
        ident, salt = str(uuid.uuid4()), secrets.token_bytes(16)
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
        encoded = "scrypt$16384$8$1$" + salt.hex() + "$" + derived.hex()
        with self.connect() as db:
            db.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)", (ident, email.casefold(), encoded, _now()))
            db.execute("INSERT INTO memberships(workspace_id,user_id,role,created_at) VALUES(?,?,?,?)", (workspace_id, ident, role, _now()))
        return ident

    def authenticate_user(self, email: str, password: str) -> dict[str, str] | None:
        with self.connect() as db:
            row = db.execute("SELECT u.id,u.password_hash,m.workspace_id,m.role FROM users u JOIN memberships m ON m.user_id=u.id WHERE u.email=? ORDER BY m.created_at LIMIT 1",
                             (email.casefold(),)).fetchone()
        if row is None:
            return None
        try:
            _, n, r, p, salt_hex, expected = row["password_hash"].split("$")
            actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p)).hex()
        except (ValueError, TypeError):
            return None
        if not hmac.compare_digest(actual, expected):
            return None
        return {"user_id": row["id"], "workspace_id": row["workspace_id"], "role": row["role"]}


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    repository_path: str = Field(min_length=1, max_length=2048)


class ContractInput(BaseModel):
    content: dict[str, Any]


class BehaviorInput(BaseModel):
    project_id: str
    text: str = Field(min_length=1, max_length=2000)


class CheckInput(BaseModel):
    project_id: str
    behavior_id: str
    content: dict[str, Any]


class UserInput(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=1024)
    role: str = "Member"


class LoginInput(BaseModel):
    email: str
    password: str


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
            "<script>const csrf=()=>sessionStorage.getItem('projectmind-csrf')||'';document.querySelectorAll('form[data-api]').forEach(f=>f.addEventListener('submit',async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(f));if(f.dataset.api==='/api/v1/contracts'){d.content={project_id:d.project_id,id:'WEB-DRAFT',title:d.title,why:d.why,criteria:[{id:'AC-1',text:d.behavior,steps:[]}],schema_version:1}}if(f.dataset.api==='/api/v1/checks'){d.content=JSON.parse(d.content);d.project_id=document.querySelector('#project_id').value}const s=document.querySelector('#status');s.textContent='Saving…';try{const r=await fetch(f.dataset.api,{method:f.dataset.method||'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf()},body:JSON.stringify(d)});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Request failed');s.textContent='Saved';location.reload()}catch(x){s.textContent=x.message+' Retry or inspect the API error.'}}));document.querySelectorAll('[data-approve]').forEach(b=>b.addEventListener('click',async()=>{const s=document.querySelector('#status');s.textContent='Approving…';try{const r=await fetch('/api/v1/behaviors/'+encodeURIComponent(b.dataset.approve)+'/approve',{method:'POST',headers:{'X-CSRF-Token':csrf()}});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Approval failed');location.reload()}catch(x){s.textContent=x.message+' Retry after checking your role.'}}));document.querySelectorAll('[data-contract-approve]').forEach(b=>b.addEventListener('click',async()=>{const s=document.querySelector('#status');s.textContent='Approving contract…';try{const r=await fetch('/api/v1/contracts/'+encodeURIComponent(b.dataset.contractApprove)+'/approve',{method:'POST',headers:{'X-CSRF-Token':csrf()}});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Approval failed');location.reload()}catch(x){s.textContent=x.message+' Retry after checking behavior completeness and your role.'}}));document.querySelectorAll('[data-lock]').forEach(b=>b.addEventListener('click',async()=>{const s=document.querySelector('#status');try{const r=await fetch('/api/v1/checks/'+encodeURIComponent(b.dataset.lock)+'/lock',{method:'POST',headers:{'X-CSRF-Token':csrf()}});const j=await r.json();if(!r.ok)throw Error(j.error?.message||'Lock failed');location.reload()}catch(x){s.textContent=x.message+' Inspect the check and retry.'}}));</script></body></html>")


def create_app(database: str | Path, *, local_mode: bool = True, requests_per_minute: int = 120,
               session_secret: str | None = None) -> FastAPI:
    database = Path(database)
    store = Store(database)
    default_workspace = "local"
    with store.connect() as db:
        db.execute("INSERT OR IGNORE INTO workspaces(id,name,created_at) VALUES(?,?,?)", (default_workspace, "Local workspace", _now()))
    app = FastAPI(title="ProjectMind local API", version="1.0.0", openapi_url="/api/v1/openapi.json", docs_url="/api/v1/docs")
    app.add_middleware(SessionMiddleware, secret_key=session_secret or os.environ.get("PROJECTMIND_SESSION_SECRET") or secrets.token_urlsafe(48),
                       https_only=not local_mode, same_site="strict", max_age=28800)
    app.state.store = store
    app.state.repository_root = database.resolve().parent.parent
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
        session = request.session
        if session.get("user_id"):
            if authorization:
                session = {}
            else:
                if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                    supplied = request.headers.get("X-CSRF-Token", "")
                    if not supplied or not hmac.compare_digest(supplied, str(session.get("csrf", ""))):
                        raise ApiError(403, "csrf_failed", "Session request needs the current X-CSRF-Token.")
                with store.connect() as db:
                    member = db.execute("SELECT role FROM memberships WHERE user_id=? AND workspace_id=?",
                                        (session["user_id"], session["workspace_id"])).fetchone()
                if member is None:
                    raise ApiError(401, "unauthorized", "Workspace membership was revoked; sign in again.")
                return {"workspace_id": session["workspace_id"], "role": member["role"], "token_id": "session:" + session["user_id"]}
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

    @app.post("/api/v1/auth/setup", status_code=201)
    def initial_owner(body: UserInput):
        if local_mode:
            raise ApiError(404, "not_found", "Owner setup is available only in team mode.")
        with store.connect() as db:
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise ApiError(409, "setup_complete", "An owner already exists; ask an Owner to create additional accounts.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.email):
            raise ApiError(422, "validation_error", "Enter a valid email address.")
        try:
            user_id = store.create_user(app.state.default_workspace, body.email, body.password, "Owner")
        except sqlite3.IntegrityError as exc:
            raise ApiError(409, "setup_conflict", "An account already exists; sign in or ask the Owner for access.") from exc
        return {"id": user_id, "email": body.email.casefold(), "role": "Owner"}

    @app.post("/api/v1/auth/login")
    def login(body: LoginInput, request: Request):
        user = store.authenticate_user(body.email, body.password)
        if user is None:
            raise ApiError(401, "unauthorized", "Email or password is incorrect.")
        request.session.clear()
        csrf = secrets.token_urlsafe(24)
        request.session.update(user)
        request.session["csrf"] = csrf
        return {"authenticated": True, "csrf_token": csrf, "workspace_id": user["workspace_id"], "role": user["role"]}

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, authorization: str | None = Header(default=None)):
        if request.session.get("user_id"):
            # Validate CSRF before clearing the session.
            actor(request, authorization)
            request.session.clear()
        return {"authenticated": False}

    @app.post("/api/v1/users", status_code=201)
    def create_user(body: UserInput, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin"})
        if body.role == "Owner" and who["role"] != "Owner":
            raise ApiError(403, "forbidden", "Only an Owner may create another Owner.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.email):
            raise ApiError(422, "validation_error", "Enter a valid email address.")
        try:
            user_id = store.create_user(who["workspace_id"], body.email, body.password, body.role)
        except ValueError as exc:
            raise ApiError(422, "validation_error", str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise ApiError(409, "already_exists", "An account with this email address already exists.") from exc
        return {"id": user_id, "email": body.email.casefold(), "role": body.role}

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
            criteria = content.get("criteria", [])
            if isinstance(criteria, list):
                for criterion in criteria:
                    text = criterion.get("text") if isinstance(criterion, dict) else None
                    if isinstance(text, str) and text.strip():
                        db.execute("INSERT INTO behaviors(id,workspace_id,project_id,contract_id,text,status,created_at) VALUES(?,?,?,?,?,?,?)",
                                   (str(uuid.uuid4()), who["workspace_id"], project_id, ident, text.strip(), "draft", created))
        return {"id": ident, "project_id": project_id, "version": version, "contract_hash": digest, "created_at": created}

    @app.post("/api/v1/contracts/{contract_id}/approve")
    def approve_contract(contract_id: str, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        ident = str(uuid.uuid4())
        with store.connect() as db:
            contract = db.execute("SELECT project_id FROM contracts WHERE id=? AND workspace_id=?", (contract_id, who["workspace_id"])).fetchone()
            if contract is None:
                raise ApiError(404, "not_found", "Contract was not found in this workspace.")
            count = db.execute("SELECT COUNT(*) FROM behaviors WHERE contract_id=? AND workspace_id=?", (contract_id, who["workspace_id"])).fetchone()[0]
            if count < 1:
                raise ApiError(409, "approval_blocked", "Add at least one observable behavior before approving this contract.")
            db.execute("INSERT INTO approvals(id,workspace_id,project_id,object_type,object_id,actor_token_id,created_at) VALUES(?,?,?,?,?,?,?)",
                       (ident, who["workspace_id"], contract["project_id"], "contract", contract_id, who["token_id"], _now()))
            db.execute("UPDATE behaviors SET status='approved' WHERE contract_id=? AND workspace_id=?", (contract_id, who["workspace_id"]))
            db.execute("INSERT INTO audit_log(workspace_id,actor_token_id,action,object_id,created_at) VALUES(?,?,?,?,?)",
                       (who["workspace_id"], who["token_id"], "contract.approve", contract_id, _now()))
        return {"id": contract_id, "status": "approved", "approval_id": ident}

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

    @app.get("/api/v1/checks")
    def list_checks(request: Request, authorization: str | None = Header(default=None), project_id: str | None = None):
        who = actor(request, authorization)
        with store.connect() as db:
            if project_id:
                scoped_project(db, project_id, who["workspace_id"])
                rows = db.execute("SELECT * FROM checks WHERE workspace_id=? AND project_id=? ORDER BY created_at DESC", (who["workspace_id"], project_id)).fetchall()
            else:
                rows = db.execute("SELECT * FROM checks WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
        return {"items": [{**dict(row), "content": json.loads(row["content_json"])} for row in rows]}

    @app.post("/api/v1/checks", status_code=201)
    def create_check(body: CheckInput, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        content = json.dumps(body.content, sort_keys=True, separators=(",", ":"))
        ident, created = str(uuid.uuid4()), _now()
        with store.connect() as db:
            scoped_project(db, body.project_id, who["workspace_id"])
            behavior = db.execute("SELECT id FROM behaviors WHERE id=? AND project_id=? AND workspace_id=? AND status='approved'",
                                  (body.behavior_id, body.project_id, who["workspace_id"])).fetchone()
            if behavior is None:
                raise ApiError(409, "check_blocked", "Checks can only be attached to an approved behavior.")
            digest = hashlib.sha256(content.encode()).hexdigest()
            db.execute("INSERT INTO checks(id,workspace_id,project_id,behavior_id,content_json,content_hash,locked,created_at) VALUES(?,?,?,?,?,?,0,?)",
                       (ident, who["workspace_id"], body.project_id, body.behavior_id, content, digest, created))
        return {"id": ident, "content_hash": digest, "locked": False, "created_at": created}

    @app.post("/api/v1/checks/{check_id}/lock")
    def lock_check(check_id: str, request: Request, authorization: str | None = Header(default=None)):
        who = actor(request, authorization)
        require(who, {"Owner", "Admin", "Member"})
        with store.connect() as db:
            row = db.execute("SELECT id,content_json,content_hash FROM checks WHERE id=? AND workspace_id=?", (check_id, who["workspace_id"])).fetchone()
            if row is None:
                raise ApiError(404, "not_found", "Check was not found in this workspace.")
            actual = hashlib.sha256(row["content_json"].encode()).hexdigest()
            if actual != row["content_hash"]:
                raise ApiError(409, "check_tampered", "Check content hash no longer matches its approved content.")
            db.execute("UPDATE checks SET locked=1 WHERE id=?", (check_id,))
        return {"id": check_id, "locked": True, "content_hash": actual}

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
        css = files("projectmind").joinpath("static", "tokens.css")
        return Response(css.read_text(encoding="utf-8"), media_type="text/css")

    @app.get("/", include_in_schema=False)
    def home(request: Request):
        return RedirectResponse("/screens/projects" if local_mode or request.session.get("user_id") else "/login")

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_page():
        return HTMLResponse("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Sign in · ProjectMind</title><link rel=stylesheet href=/static/tokens.css><main><h1>Sign in to ProjectMind</h1><form id=login><label for=email>Email</label><input id=email type=email required autocomplete=username><label for=password>Password</label><input id=password type=password required autocomplete=current-password><button>Sign in</button></form><p id=status role=status aria-live=polite>Use your workspace account.</p><script>document.querySelector('#login').addEventListener('submit',async e=>{e.preventDefault();const status=document.querySelector('#status');status.textContent='Signing in…';try{const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:document.querySelector('#email').value,password:document.querySelector('#password').value})});const data=await r.json();if(!r.ok)throw Error(data.error?.message||'Sign in failed');sessionStorage.setItem('projectmind-csrf',data.csrf_token);location.href='/screens/projects'}catch(error){status.textContent=error.message+' Check the account and retry.'}})</script></main></html>")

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
            check_rows = db.execute("SELECT id,behavior_id,content_hash,locked,created_at FROM checks WHERE workspace_id=? ORDER BY created_at DESC", (who["workspace_id"],)).fetchall()
            approvals = {row[0] for row in db.execute("SELECT object_id FROM approvals WHERE workspace_id=? AND object_type='contract'", (who["workspace_id"],)).fetchall()}
            members = db.execute("SELECT u.email,m.role,m.created_at FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.workspace_id=? ORDER BY m.created_at", (who["workspace_id"],)).fetchall()
            settings = db.execute("SELECT key,value_json FROM settings WHERE workspace_id=? ORDER BY key", (who["workspace_id"],)).fetchall()
        stored_reports = []
        report_root = app.state.repository_root / ".projectmind" / "runs"
        if report_root.is_dir():
            for path in sorted(report_root.glob("*/report.json"), reverse=True):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if data.get("schema_version", 1) > 1:
                        continue
                    stored_reports.append(data)
                except (OSError, json.JSONDecodeError):
                    continue
        stored_reports = stored_reports[:20]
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
            contract_entries_list = []
            for row in contracts:
                contract_id = row["id"]
                title = html.escape(json.loads(row["content_json"]).get("title", "Untitled"))
                status = "approved" if contract_id in approvals else "draft"
                button = "" if contract_id in approvals else f'<button type=button data-contract-approve="{html.escape(contract_id)}">Approve contract</button>'
                contract_entries_list.append(f'<li>Version {row["version"]}: {title} · {status} {button}</li>')
            contract_entries = "".join(contract_entries_list)
            body = f'<section class=card><h2>Contract versions</h2><ul>{contract_entries}</ul>{"" if contract_entries else "<p class=empty>No contract versions yet.</p>"}</section><section class=card><h2>Behaviors</h2><ul>{entries}</ul>{"" if entries else "<p class=empty>No behaviors yet. Add one in New feature contract.</p>"}</section><section class=card><h2>Add behavior</h2><form data-api=/api/v1/behaviors><label for=project_id>Project</label><select id=project_id name=project_id>{project_options}</select><label for=text>Observable result</label><textarea id=text name=text required></textarea><button>Save behavior</button></form></section>'
        elif screen == "checks":
            check_entries = []
            for row in check_rows:
                ident = html.escape(row["id"])
                state = "locked" if row["locked"] else "unlocked"
                button = "" if row["locked"] else f'<button type=button data-lock="{ident}">Lock check</button>'
                check_entries.append(f'<li><code>{ident}</code> · {html.escape(row["content_hash"][:12])} · {state} {button}</li>')
            rows = "".join(check_entries)
            behavior_options = "".join(f'<option value="{html.escape(row["id"])}">{html.escape(row["text"])}</option>' for row in behaviors if row["status"] == "approved")
            body = f'<section class=card><h2>Checks</h2><ul>{rows}</ul>{"" if rows else "<p class=empty>No checks have been created for approved behaviors.</p>"}</section><section class=card><h2>Add a check record</h2><form data-api=/api/v1/checks><label for=project_id>Project</label><select id=project_id name=project_id>{project_options}</select><label for=behavior_id>Approved behavior</label><select id=behavior_id name=behavior_id>{behavior_options}</select><label for=content>Check definition (JSON)</label><textarea id=content name=content required>{"{}"}</textarea><button>Add check</button></form></section><p class=muted>Generated executable checks remain managed by the CLI; this API stores and locks their reviewed definitions.</p>'
        elif screen == "setup":
            body = f'<section class=card><h2>Run verification</h2><label for=run_project>Project</label><select id=run_project>{project_options}</select><p class=state>Repository execution is not started by this web page. In the connected repository, run <code>projectmind verify --yes</code> after reviewing the trust prompt.</p><p class=muted>Run status and reports appear here when a run is stored.</p></section>'
        elif screen == "report":
            item = next((row for row in runs if row["report_json"]), None)
            report = (json.loads(item["report_json"]) if item else (stored_reports[0] if stored_reports else None))
            body = (f'<section class=card><p><strong>{html.escape(str(report.get("trust_grade","Unverified")))} · {html.escape(str((report.get("gate") or {}).get("verdict","Unverified")))}</strong></p><pre>{html.escape(json.dumps(report,indent=2)[:12000])}</pre></section>' if report else '<section class=card><p class=empty>No stored report is available. Run verification in the repository to populate this screen.</p></section>')
        elif screen == "evidence":
            entries = "".join(f'<li>{html.escape(row["text"])} — {html.escape(row["status"])}</li>' for row in behaviors)
            report_criteria = (stored_reports[0].get("criteria") or {}) if stored_reports else {}
            evidence_entries = "".join(f'<li>{html.escape(key)} — {html.escape(str(value.get("status", "Unverified")))} <pre>{html.escape(json.dumps(value.get("evidence", []), ensure_ascii=False))}</pre></li>' for key, value in report_criteria.items())
            body = f'<section class=card><h2>Behavior evidence</h2><ul>{entries}{evidence_entries}</ul>{"" if entries or evidence_entries else "<p class=empty>No behavior evidence yet.</p>"}</section>'
        elif screen == "history":
            history_rows = []
            for row in (stored_reports or [dict(row) for row in runs]):
                run_id = html.escape(str(row.get("run_id", row.get("id", ""))))
                status = html.escape(str((row.get("gate") or {}).get("verdict", row.get("status", "Unknown"))))
                created_at = html.escape(str(row.get("created_at", "")))
                history_rows.append(f"<tr><td>{run_id}</td><td>{status}</td><td>{created_at}</td></tr>")
            entries = "".join(history_rows)
            body = f'<section class=card><h2>Recent runs</h2>{"<table><thead><tr><th>Run ID</th><th>Status</th><th>Created</th></tr></thead><tbody>"+entries+"</tbody></table>" if entries else "<p class=empty>No runs stored yet.</p>"}</section>'
        elif screen == "ledger":
            body = f'<section class=card><h2>Reliability trends</h2><p>{len(runs)} stored run(s), {len(contracts)} contract version(s), {len(behaviors)} behavior(s).</p><p class=muted>The agent ledger CLI summarizes claims from verification reports; no claims are inferred from missing data.</p><code>projectmind ledger</code></section>'
        elif screen == "settings":
            rows = "".join(f'<li>{html.escape(row["key"])}: {html.escape(row["value_json"][:300])}</li>' for row in settings)
            body = f'<section class=card><h2>Local settings</h2><p>No telemetry or network access is enabled by the web app. Integration secrets belong in environment variables and are never stored in this database.</p><ul>{rows}</ul>{"" if rows else "<p class=empty>No workspace preferences are configured.</p>"}<p class=muted>Thresholds, retention, webhooks, and provider controls are available through local configuration.</p></section>'
        elif screen == "team":
            member_rows = "".join(f'<tr><td>{html.escape(row["email"])}</td><td>{html.escape(row["role"])}</td><td>{html.escape(row["created_at"])}</td></tr>' for row in members)
            role_options = "".join(f'<option>{role}</option>' for role in ("Admin", "Member", "Reviewer", "Agent"))
            body = f'<section class=card><h2>Workspace access</h2><p>Current role: <strong>{html.escape(who["role"])}</strong></p>{"<table><thead><tr><th>Email</th><th>Role</th><th>Added</th></tr></thead><tbody>"+member_rows+"</tbody></table>" if member_rows else "<p class=empty>No team accounts have been created.</p>"}<p class=muted>Workspace-scoped bearer tokens are stored as hashes. Roles: Owner, Admin, Member, Reviewer, Agent.</p></section><section class=card><h2>Add member</h2><form data-api=/api/v1/users><label for=email>Email</label><input id=email name=email type=email required><label for=password>Temporary password (12 characters minimum)</label><input id=password name=password type=password minlength=12 required><label for=role>Role</label><select id=role name=role>{role_options}</select><button>Add member</button></form></section>'
        elif screen == "ci":
            body = '<section class=card><h2>GitHub Actions</h2><p>Generate a workflow without committing it:</p><pre>projectmind gh-action</pre><p>Or add the composite action in <code>action/action.yml</code> to your workflow.</p></section>'
        page = _screen_html(screen, who["workspace_id"], selected_project, body)
        return HTMLResponse(page)

    return app


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        self.status, self.code, self.message, self.details = status, code, message, details or {}
