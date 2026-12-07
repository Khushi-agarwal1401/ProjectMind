"""Local-first versioned REST API; data access always includes workspace scope."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

try:
    from fastapi import FastAPI, Header, Request
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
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
            for file in sorted((Path(__file__).parent / "migrations").glob("[0-9][0-9][0-9].sql")):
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

    return app


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        self.status, self.code, self.message, self.details = status, code, message, details or {}
