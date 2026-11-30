import hashlib
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.exc import DBAPIError, TimeoutError as DatabaseTimeout
from starlette.middleware.trustedhost import TrustedHostMiddleware

from demo_credentials import CREDENTIALS
from upstream import SandboxFailure, call_sandbox
from storage import database, require_schema, database_ready
from workspace import routes
from local_identity import actor_from_header

ADMIN_TOKEN = os.getenv("BRIEFKEY_ADMIN_TOKEN")
DEVELOPER_TOKEN = os.getenv("BRIEFKEY_DEVELOPER_TOKEN")
if not ADMIN_TOKEN or not DEVELOPER_TOKEN or ADMIN_TOKEN == DEVELOPER_TOKEN:
    raise RuntimeError("Configure two distinct demo account tokens")
AGENT_TOKEN = os.getenv("BRIEFKEY_AGENT_TOKEN")
if AGENT_TOKEN and AGENT_TOKEN in (ADMIN_TOKEN, DEVELOPER_TOKEN):
    raise RuntimeError("Configure an agent token distinct from both demo accounts")
GRANT_SECONDS = 300

@asynccontextmanager
async def lifespan(_app):
    require_schema()
    yield


app = FastAPI(title="Briefkey", version="0.1.1", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def response_headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/readyz", include_in_schema=False)
def ready():
    if not database_ready():
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}


@app.exception_handler(DBAPIError)
@app.exception_handler(DatabaseTimeout)
async def unavailable_database(_request, _error):
    return JSONResponse({"detail": "Database operation unavailable"}, status_code=503)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _error):
    # Validation input can include credential material.
    return JSONResponse({"detail": "Request fields are invalid"}, status_code=422)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def matches(header: str, token: str) -> bool:
    scheme, _, supplied = header.partition(" ")
    return scheme.lower() == "bearer" and secrets.compare_digest(digest(supplied), digest(token))


@app.get("/", response_class=HTMLResponse)
def home():
    return Path(__file__).with_name("index.html").read_text(encoding="utf-8")


def actor_for(authorization: str) -> str:
    if matches(authorization, ADMIN_TOKEN):
        return "owner"
    if matches(authorization, DEVELOPER_TOKEN):
        return "developer"
    if AGENT_TOKEN and matches(authorization, AGENT_TOKEN):
        return "agent"
    if authorization.partition(" ")[2].startswith("bk_dev_"):
        with database() as connection:
            actor = actor_from_header(connection, authorization)
        if actor:
            return actor
    raise HTTPException(401, "Demo account token required")


def require_owner(authorization: str) -> None:
    if actor_for(authorization) != "owner":
        raise HTTPException(403, "Project owner required")


def record(connection, actor, action, subject, version=None, grant_id=None):
    connection.execute(
        """INSERT INTO activity (actor, action, subject, version, occurred_at, grant_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (actor, action, subject, version, int(time.time()), grant_id),
    )


@app.get("/project")
def project(authorization: str = Header(default="")):
    actor = actor_for(authorization)
    with database() as connection:
        member = connection.execute("SELECT 1 FROM members WHERE actor = 'developer'").fetchone()
    return {
        "actor": actor,
        "developer_has_access": bool(member),
        "actions": list(CREDENTIALS) if actor == "owner" else
        [scope for scope in CREDENTIALS if scope != "reveal"] if member else [],
    }


@app.put("/project/developer")
def add_developer(authorization: str = Header(default="")):
    require_owner(authorization)
    with database(write=True) as connection:
        if connection.execute("INSERT INTO members VALUES ('developer') ON CONFLICT DO NOTHING").rowcount:
            record(connection, "owner", "access granted", "developer")
    return {"developer_has_access": True}


@app.delete("/project/developer")
def remove_developer(authorization: str = Header(default="")):
    require_owner(authorization)
    with database(write=True) as connection:
        if connection.execute("DELETE FROM members WHERE actor = 'developer'").rowcount:
            revoked = connection.execute(
                """UPDATE grants SET revoked_at = ?
                   WHERE actor = 'developer' AND used_at IS NULL AND revoked_at IS NULL
                   RETURNING public_id, scope""",
                (int(time.time()),),
            ).fetchall()
            for row in revoked:
                record(connection, "owner", "grant revoked", row["scope"], grant_id=row["public_id"])
            record(connection, "owner", "access removed", "developer")
    return {"developer_has_access": False}


@app.get("/project/activity")
def activity(response: Response, authorization: str = Header(default="")):
    require_owner(authorization)
    response.headers["Cache-Control"] = "no-store"
    with database() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM activity ORDER BY id DESC")]


@app.get("/project/grants")
def list_grants(response: Response, authorization: str = Header(default="")):
    require_owner(authorization)
    response.headers["Cache-Control"] = "no-store"
    with database() as connection:
        rows = connection.execute(
            """SELECT public_id, actor, scope, expires_at FROM grants
               WHERE used_at IS NULL AND revoked_at IS NULL AND expires_at > ?
               ORDER BY expires_at DESC, public_id""",
            (int(time.time()),),
        )
        return [dict(row) for row in rows]


@app.delete("/project/grants/{grant_id}", status_code=204)
def revoke_grant(grant_id: str, authorization: str = Header(default="")):
    require_owner(authorization)
    now = int(time.time())
    with database(write=True) as connection:
        row = connection.execute(
            """UPDATE grants SET revoked_at = ?
               WHERE public_id = ? AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?
               RETURNING scope""",
            (now, grant_id, now),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Active grant not found")
        record(connection, "owner", "grant revoked", row["scope"], grant_id=grant_id)


@app.post("/grants", status_code=201)
def issue_grant(response: Response, scope: str = "status", authorization: str = Header(default="")):
    actor = actor_for(authorization)
    if actor not in {"owner", "developer"}:
        raise HTTPException(403, "Use workspace operations with this account")
    if scope not in CREDENTIALS:
        raise HTTPException(404, "Unknown demo action")
    if scope == "reveal" and actor != "owner":
        raise HTTPException(403, "Reveal permission required")
    grant_id = uuid4().hex
    grant = "bk_" + secrets.token_urlsafe(32)
    expires_at = int(time.time()) + GRANT_SECONDS
    with database(write=True) as connection:
        inserted = connection.execute(
            """INSERT INTO grants (digest, expires_at, scope, actor, public_id)
               SELECT ?, ?, ?, ?, ?
               WHERE ? = 'owner' OR EXISTS (SELECT 1 FROM members WHERE actor = ?)""",
            (digest(grant), expires_at, scope, actor, grant_id, actor, actor),
        ).rowcount
        if not inserted:
            raise HTTPException(403, "Project membership required")
        record(connection, actor, "grant issued", scope, grant_id=grant_id)
    response.headers["Cache-Control"] = "no-store"
    return {"grant_id": grant_id, "token": grant, "expires_at": expires_at, "scope": scope}


@app.post("/sandbox/{scope}")
def use_grant(scope: str, response: Response, authorization: str = Header(default="")):
    if scope not in CREDENTIALS:
        raise HTTPException(404, "Unknown demo action")
    response.headers["Cache-Control"] = "no-store"
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith("bk_"):
        raise HTTPException(401, "Sandbox grant required")
    now = int(time.time())
    with database(write=True) as connection:
        consumed = connection.execute(
            """UPDATE grants SET used_at = ?
               WHERE digest = ? AND used_at IS NULL AND expires_at > ? AND scope = ? AND revoked_at IS NULL
               AND public_id IS NOT NULL AND (scope != 'reveal' OR actor = 'owner')
               AND (actor = 'owner' OR EXISTS (SELECT 1 FROM members WHERE members.actor = grants.actor))
               RETURNING actor, public_id""",
            (now, digest(token), now, scope),
        ).fetchone()
        if not consumed:
            raise HTTPException(401, "Grant is invalid, expired or already used")
        actor, grant_id = consumed["actor"], consumed["public_id"]
        record(connection, actor, "credential revealed" if scope == "reveal" else "operation started", scope, "demo-v1", grant_id)

    if scope == "reveal":
        return {"value": CREDENTIALS[scope]}

    try:
        call_sandbox(scope, CREDENTIALS[scope])
    except SandboxFailure as error:
        with database(write=True) as connection:
            action = "operation outcome unknown" if error.reason == "outcome_unknown" else "operation failed"
            record(connection, actor, action, scope, "demo-v1", grant_id)
        raise
    with database(write=True) as connection:
        record(connection, actor, "credential used", scope, "demo-v1", grant_id)
    return {"status": "ok"}


app.include_router(routes(actor_for))


@app.get("/workspace-ui", response_class=HTMLResponse)
def workspace_ui():
    return Path(__file__).with_name("workspace.html").read_text(encoding="utf-8")


@app.get("/workspace-script", include_in_schema=False)
def workspace_script():
    return Response(
        Path(__file__).with_name("workspace.js").read_text(encoding="utf-8"),
        media_type="text/javascript",
    )
