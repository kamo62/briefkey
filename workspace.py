"""Development workspace for a single Briefkey installation."""

import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field, SecretStr

import agent_execution
import app_sessions
import applications
import credential_store
import local_identity
from application_contracts import ADAPTERS, DEFAULT_APPLICATION
from catalogue import DEFAULT_ITEM, ITEM_PATTERN, check_availability
from credential_batch import CredentialBatch, CredentialWrite, apply_batch, inspect_batch
from storage import database
from upstream import SandboxFailure, call_sandbox
from workspace_audit import PAGE_SIZE, audit_filters, export_events, record, select_events


Slug = Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{0,47}$")]
AgentState = Literal["approved", "denied"]


def now():
    return int(time.time())


class ProjectCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    name: str = Field(min_length=1, max_length=100)


class MemberAccess(BaseModel):
    can_reveal: bool = False


class InviteCreate(MemberAccess):
    display_name: str = Field(min_length=1, max_length=100)


class InviteAccept(BaseModel):
    token: SecretStr = Field(min_length=1, max_length=256)


class CredentialRestore(BaseModel):
    expected_version: int = Field(ge=1)
    source_version: int = Field(ge=1)


class CredentialState(BaseModel):
    retired: bool


class PromotionTarget(BaseModel):
    environment: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    alias: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    expected_version: int = Field(ge=0)


class CredentialPromotion(BaseModel):
    source_version: int = Field(ge=1)
    destination: PromotionTarget


class ApplicationCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    name: str = Field(min_length=1, max_length=100)
    adapter: Literal["payments", "notifications"]
    alias: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    restricted: bool = False


class ApplicationAccess(BaseModel):
    enabled: bool


class ApplicationState(BaseModel):
    disabled: bool


class CatalogueRequest(BaseModel):
    item: str = Field(default=DEFAULT_ITEM, pattern=ITEM_PATTERN)


class Decision(BaseModel):
    state: AgentState


def environment_access(connection, project, environment, actor, *, reveal=False):
    if actor == "owner":
        if not connection.execute(
            "SELECT 1 FROM environments WHERE project = ? AND slug = ?", (project, environment)
        ).fetchone():
            raise HTTPException(404, "Environment not found")
        return
    row = connection.execute(
        """SELECT can_reveal FROM workspace_members
           WHERE project = ? AND environment = ? AND actor = ?""",
        (project, environment, actor),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Environment not found")
    if reveal and (not local_identity.is_developer(actor) or not row["can_reveal"]):
        raise HTTPException(403, "Reveal permission required")


def revoke_requests(connection, project, environment):
    rows = connection.execute(
        """UPDATE agent_requests SET state = 'revoked'
           WHERE project = ? AND environment = ? AND state IN ('pending', 'approved')
           RETURNING id""",
        (project, environment),
    ).fetchall()
    for row in rows:
        record(connection, project, environment, "owner", "request revoked", "catalogue", request_id=row["id"])


def routes(actor_for):
    router = APIRouter(prefix="/workspace")

    def identity(authorization: str = Header(default="")):
        return actor_for(authorization)

    def owner(actor: str = Depends(identity)):
        if actor != "owner":
            raise HTTPException(403, "Project owner required")

    def agent(actor: str = Depends(identity)):
        if actor != "agent":
            raise HTTPException(403, "Agent identity required")

    @router.get("/identity")
    def account_identity(response: Response, actor: str = Depends(identity)):
        response.headers["Cache-Control"] = "no-store"
        with database() as connection:
            row = connection.execute(
                "SELECT display_name FROM local_accounts WHERE id = ?", (actor,)
            ).fetchone()
        return {"actor": actor, "display_name": row["display_name"] if row else actor}

    @router.get("/accounts", dependencies=[Depends(owner)])
    def accounts(
        after: str | None = Query(None, pattern=local_identity.IDENTITY_PATTERN),
        limit: int = Query(50, ge=1, le=100),
    ):
        with database() as connection:
            return local_identity.directory(connection, after, limit)

    @router.delete("/accounts/{account}", status_code=204, dependencies=[Depends(owner)])
    def disable_account(
        account: Annotated[str, Path(pattern=local_identity.IDENTITY_PATTERN)],
    ):
        with database(write=True) as connection:
            timestamp = now()
            for scope in local_identity.disable_account(connection, account, timestamp):
                project, environment = scope["project"], scope["environment"]
                record(connection, project, environment, "owner", "account disabled", account)
                for session in app_sessions.revoke_member(connection, project, environment, account, timestamp):
                    record(connection, project, environment, "owner", "app session revoked",
                           session["application"], request_id=session["id"])

    @router.post("/invite-acceptance", status_code=201)
    def accept_project_invite(body: InviteAccept, response: Response):
        with database(write=True) as connection:
            invite, actor, token = local_identity.accept_invite(
                connection, body.token.get_secret_value(), now(),
            )
            record(connection, invite["project"], invite["environment"], actor,
                   "invitation accepted", actor, request_id=invite["id"])
        response.headers["Cache-Control"] = "no-store"
        return {"actor": actor, "token": token, "project": invite["project"], "environment": invite["environment"]}

    @router.get("/projects")
    def projects(actor: str = Depends(identity)):
        with database() as connection:
            rows = connection.execute(
                """SELECT DISTINCT p.slug, p.name FROM projects p
                   LEFT JOIN workspace_members m ON m.project = p.slug
                   WHERE ? = 'owner' OR m.actor = ? ORDER BY p.slug""",
                (actor, actor),
            )
            return [dict(row) for row in rows]

    @router.post("/projects", status_code=201, dependencies=[Depends(owner)])
    def create_project(body: ProjectCreate):
        with database(write=True) as connection:
            result = connection.execute(
                "INSERT INTO projects VALUES (?, ?) ON CONFLICT DO NOTHING", (body.slug, body.name)
            )
            if not result.rowcount:
                raise HTTPException(409, "Project already exists")
            connection.execute("INSERT INTO environments VALUES (?, 'dev')", (body.slug,))
            record(connection, body.slug, "dev", "owner", "project created", body.slug)
        return {"project": body.slug, "environment": "dev"}

    @router.get("/projects/{project}/environments")
    def environments(project: Slug, actor: str = Depends(identity)):
        with database() as connection:
            rows = connection.execute(
                """SELECT e.slug, CASE WHEN m.can_reveal THEN 1 ELSE 0 END AS can_reveal
                   FROM environments e LEFT JOIN workspace_members m
                     ON m.project = e.project AND m.environment = e.slug AND m.actor = ?
                   WHERE e.project = ? AND (? = 'owner' OR m.actor IS NOT NULL) ORDER BY e.slug""",
                (actor, project, actor),
            )
            return [dict(row) for row in rows]

    prefix = "/projects/{project}/environments/{environment}"

    @router.put(prefix, status_code=204, dependencies=[Depends(owner)])
    def create_environment(project: Slug, environment: Slug):
        with database(write=True) as connection:
            if not connection.execute("SELECT 1 FROM projects WHERE slug = ?", (project,)).fetchone():
                raise HTTPException(404, "Project not found")
            result = connection.execute(
                "INSERT INTO environments VALUES (?, ?) ON CONFLICT DO NOTHING", (project, environment)
            )
            if result.rowcount:
                record(connection, project, environment, "owner", "environment created", environment)

    @router.get(prefix + "/members", dependencies=[Depends(owner)])
    def members(project: Slug, environment: Slug):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            rows = connection.execute(
                """SELECT m.actor, m.can_reveal, COALESCE(a.display_name, m.actor) AS display_name
                   FROM workspace_members m LEFT JOIN local_accounts a ON a.id = m.actor
                   WHERE m.project = ? AND m.environment = ? ORDER BY display_name, m.actor""",
                (project, environment),
            )
            return [dict(row) for row in rows]

    @router.put(prefix + "/members/{member}", status_code=204, dependencies=[Depends(owner)])
    def set_member(project: Slug, environment: Slug, member: str, body: MemberAccess):
        if member == "agent" and body.can_reveal:
            raise HTTPException(422, "Agents cannot reveal credential values")
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            if member not in {"developer", "agent"} and not local_identity.active_account(connection, member):
                raise HTTPException(404, "Active account not found")
            connection.execute(
                """INSERT INTO workspace_members VALUES (?, ?, ?, ?)
                   ON CONFLICT (project, environment, actor)
                   DO UPDATE SET can_reveal = excluded.can_reveal""",
                (project, environment, member, body.can_reveal),
            )
            record(connection, project, environment, "owner", "membership updated", member)

    @router.delete(prefix + "/members/{member}", status_code=204, dependencies=[Depends(owner)])
    def remove_member(project: Slug, environment: Slug, member: str):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            deleted = connection.execute(
                "DELETE FROM workspace_members WHERE project = ? AND environment = ? AND actor = ?",
                (project, environment, member),
            )
            if deleted.rowcount:
                record(connection, project, environment, "owner", "membership removed", member)
                for session in app_sessions.revoke_member(connection, project, environment, member, now()):
                    record(connection, project, environment, "owner", "app session revoked",
                           session["application"], request_id=session["id"])
            if member == "agent":
                revoke_requests(connection, project, environment)

    @router.get(prefix + "/invites", dependencies=[Depends(owner)])
    def invites(project: Slug, environment: Slug):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            return local_identity.list_invites(connection, project, environment, now())

    @router.post(prefix + "/invites", status_code=201, dependencies=[Depends(owner)])
    def invite_developer(project: Slug, environment: Slug, body: InviteCreate, response: Response):
        name = body.display_name.strip()
        if not name:
            raise HTTPException(422, "Display name required")
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            invite = local_identity.create_invite(connection, project, environment, name, body.can_reveal, now())
            record(connection, project, environment, "owner", "invitation issued", name, request_id=invite["id"])
        response.headers["Cache-Control"] = "no-store"
        return invite

    @router.delete(prefix + "/invites/{invite_id}", status_code=204, dependencies=[Depends(owner)])
    def revoke_invite(project: Slug, environment: Slug, invite_id: str):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            local_identity.revoke_invite(connection, project, environment, invite_id, now())
            record(connection, project, environment, "owner", "invitation revoked", "developer", request_id=invite_id)

    @router.get(prefix + "/credentials")
    def credentials(project: Slug, environment: Slug, actor: str = Depends(identity)):
        if actor == "agent":
            raise HTTPException(403, "Agent credentials are accessed through typed operations")
        with database() as connection:
            environment_access(connection, project, environment, actor)
            return credential_store.listing(connection, project, environment, actor == "owner")

    @router.post(prefix + "/credential-batches/preview", dependencies=[Depends(owner)])
    def preview_credentials(project: Slug, environment: Slug, body: CredentialBatch):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            return {"changes": inspect_batch(connection, project, environment, body.entries)}

    @router.post(prefix + "/credential-batches", status_code=201, dependencies=[Depends(owner)])
    def commit_credentials(project: Slug, environment: Slug, body: CredentialBatch):
        request_id = uuid4().hex
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            changes = apply_batch(connection, project, environment, body.entries, now(), request_id)
        return {"id": request_id, "changes": changes}

    @router.put(prefix + "/credentials/{alias}", dependencies=[Depends(owner)])
    def write_credential(project: Slug, environment: Slug, alias: Slug, body: CredentialWrite):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            version = credential_store.write(
                connection, project, environment, alias, body.value.get_secret_value(),
                body.expected_version, body.description, now(),
            )
            record(connection, project, environment, "owner", "credential version stored", alias, version)
        return {"alias": alias, "version": version}

    @router.get(prefix + "/credentials/{alias}/versions", dependencies=[Depends(owner)])
    def credential_versions(project: Slug, environment: Slug, alias: Slug, before: int | None = None):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            return credential_store.version_history(connection, project, environment, alias, before)

    @router.post(prefix + "/credentials/{alias}/restore", dependencies=[Depends(owner)])
    def restore_credential(project: Slug, environment: Slug, alias: Slug, body: CredentialRestore):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            version = credential_store.restore(
                connection, project, environment, alias, body.source_version, body.expected_version, now(),
            )
            record(connection, project, environment, "owner", "credential restored", alias, version)
        return {"alias": alias, "version": version, "restored_from": body.source_version}

    @router.post(prefix + "/credentials/{alias}/promote", status_code=201, dependencies=[Depends(owner)])
    def promote_credential(project: Slug, environment: Slug, alias: Slug, body: CredentialPromotion):
        target = body.destination
        promotion_id = uuid4().hex
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            environment_access(connection, project, target.environment, "owner")
            version = credential_store.promote(
                connection, project, environment, alias, body.source_version, target, now(),
            )
            record(connection, project, environment, "owner", "credential promoted out", alias,
                   body.source_version, promotion_id)
            record(connection, project, target.environment, "owner", "credential promoted in", target.alias,
                   version, promotion_id)
        return {"id": promotion_id, "environment": target.environment, "alias": target.alias, "version": version}

    @router.put(prefix + "/credentials/{alias}/state", status_code=204, dependencies=[Depends(owner)])
    def credential_state(project: Slug, environment: Slug, alias: Slug, body: CredentialState):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            timestamp = now()
            if not credential_store.set_retired(connection, project, environment, alias, body.retired, timestamp):
                return
            action = "credential retired" if body.retired else "credential reactivated"
            record(connection, project, environment, "owner", action, alias)
            if body.retired and alias == "catalogue":
                revoke_requests(connection, project, environment)
            if body.retired:
                for application in applications.for_credential(connection, project, environment, alias):
                    revoke_application_sessions(connection, project, environment, application, timestamp)

    @router.post(prefix + "/credentials/{alias}/reveal")
    def reveal_credential(project: Slug, environment: Slug, alias: Slug, response: Response, actor: str = Depends(identity)):
        with database(write=True) as connection:
            environment_access(connection, project, environment, actor, reveal=True)
            row = credential_store.latest(connection, project, environment, alias)
            if row is None:
                raise HTTPException(404, "Credential not found")
            value = credential_store.decrypt(project, environment, alias, row)
            record(connection, project, environment, actor, "credential revealed", alias, row["version"])
        response.headers["Cache-Control"] = "no-store"
        return {"value": value, "version": row["version"]}

    @router.get(prefix + "/activity", dependencies=[Depends(owner)])
    def activity(
        project: Slug, environment: Slug, before: int | None = Query(None, ge=1, le=2147483647),
        limit: int = Query(PAGE_SIZE, ge=1, le=100), filters=Depends(audit_filters),
    ):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            return select_events(connection, project, environment, filters, before, limit)

    @router.get(prefix + "/activity/export", dependencies=[Depends(owner)])
    def activity_export(project: Slug, environment: Slug, filters=Depends(audit_filters)):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            content = export_events(connection, project, environment, filters)
        return Response(
            content, media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="briefkey-{project}-{environment}-activity.ndjson"'},
        )

    def app_actor(actor: str = Depends(identity)):
        if actor == "agent":
            raise HTTPException(403, "Developer or owner identity required")
        return actor

    def revoke_application_sessions(connection, project, environment, application, timestamp, actor=None):
        for session in app_sessions.revoke_application(connection, project, environment, application, timestamp, actor):
            record(connection, project, environment, "owner", "app session revoked",
                   application, request_id=session["id"])

    @router.get(prefix + "/applications")
    def application_list(project: Slug, environment: Slug, actor: str = Depends(app_actor)):
        with database() as connection:
            environment_access(connection, project, environment, actor)
            return applications.list_applications(connection, project, environment, actor)

    @router.post(prefix + "/applications", status_code=201, dependencies=[Depends(owner)])
    def register_application(project: Slug, environment: Slug, body: ApplicationCreate):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            application = applications.register(
                connection, project, environment, body.slug, body.name, body.adapter, body.alias, body.restricted,
            )
            record(connection, project, environment, "owner", "application registered", body.slug)
            return application

    @router.put(prefix + "/applications/{application}/state", status_code=204, dependencies=[Depends(owner)])
    def change_application(project: Slug, environment: Slug, application: Slug, body: ApplicationState):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            timestamp = now()
            if not applications.set_disabled(connection, project, environment, application, body.disabled, timestamp):
                return
            action = "application disabled" if body.disabled else "application enabled"
            record(connection, project, environment, "owner", action, application)
            if body.disabled:
                revoke_application_sessions(connection, project, environment, application, timestamp)

    @router.get(prefix + "/applications/{application}/access", dependencies=[Depends(owner)])
    def application_access(project: Slug, environment: Slug, application: Slug):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            applications.registered(connection, project, environment, application)
            return applications.access_list(connection, project, environment, application)

    @router.put(prefix + "/applications/{application}/access/{member}", status_code=204, dependencies=[Depends(owner)])
    def set_application_access(project: Slug, environment: Slug, application: Slug, member: str, body: ApplicationAccess):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            if not applications.set_access(connection, project, environment, application, member, body.enabled):
                return
            action = "application access granted" if body.enabled else "application access removed"
            record(connection, project, environment, "owner", action, f"{application}/{member}")
            if not body.enabled:
                revoke_application_sessions(connection, project, environment, application, now(), member)

    @router.get(prefix + "/app-sessions")
    def list_payment_sessions(project: Slug, environment: Slug, actor: str = Depends(app_actor)):
        return list_app_sessions(project, environment, DEFAULT_APPLICATION, actor)

    @router.get(prefix + "/applications/{application}/sessions")
    def list_app_sessions(
        project: Slug, environment: Slug, application: Slug,
        actor: str = Depends(app_actor),
    ):
        with database() as connection:
            environment_access(connection, project, environment, actor)
            registered = applications.registered(connection, project, environment, application)
            applications.require_access(connection, project, environment, registered, actor)
            return app_sessions.active(connection, project, environment, application, actor, now())

    @router.post(prefix + "/app-sessions", status_code=201)
    def create_payment_session(project: Slug, environment: Slug, actor: str = Depends(app_actor)):
        return create_app_session(project, environment, DEFAULT_APPLICATION, actor)

    @router.post(prefix + "/applications/{application}/sessions", status_code=201)
    def create_app_session(
        project: Slug, environment: Slug, application: Slug,
        actor: str = Depends(app_actor),
    ):
        with database(write=True) as connection:
            environment_access(connection, project, environment, actor)
            registered = applications.registered(connection, project, environment, application)
            applications.require_access(connection, project, environment, registered, actor)
            if registered["disabled_at"] is not None:
                raise HTTPException(409, "Application is disabled")
            if credential_store.latest(connection, project, environment, registered["alias"]) is None:
                raise HTTPException(409, "Application credential is not configured")
            session = app_sessions.create(connection, project, environment, application, actor, now())
            record(connection, project, environment, actor, "app session issued", application, request_id=session["id"])
        return session

    @router.delete(prefix + "/app-sessions/{session_id}", status_code=204)
    def revoke_payment_session(project: Slug, environment: Slug, session_id: str, actor: str = Depends(app_actor)):
        return revoke_app_session(project, environment, session_id, DEFAULT_APPLICATION, actor)

    @router.delete(prefix + "/applications/{application}/sessions/{session_id}", status_code=204)
    def revoke_app_session(
        project: Slug, environment: Slug, session_id: str, application: Slug,
        actor: str = Depends(app_actor),
    ):
        with database(write=True) as connection:
            environment_access(connection, project, environment, actor)
            revoked = app_sessions.revoke(connection, project, environment, application, actor, session_id, now())
            record(connection, project, environment, actor, "app session revoked", application, request_id=revoked)

    @router.get(prefix + "/payments/status")
    def payments_status(project: Slug, environment: Slug, authorization: str = Header(default="")):
        return application_status(project, environment, DEFAULT_APPLICATION, authorization)

    @router.get(prefix + "/applications/{application}/status")
    def application_status(
        project: Slug, environment: Slug, application: Slug,
        authorization: str = Header(default=""),
    ):
        with database(write=True) as connection:
            session = app_sessions.authorise(connection, project, environment, application, authorization, now())
            environment_access(connection, project, environment, session["actor"])
            registered = applications.registered(connection, project, environment, application)
            applications.require_access(connection, project, environment, registered, session["actor"])
            if registered["disabled_at"] is not None:
                raise HTTPException(409, "Application is disabled")
            alias = registered["alias"]
            row = credential_store.latest(connection, project, environment, alias)
            if row is None:
                raise HTTPException(409, "Application credential is not configured")
            value = credential_store.decrypt(project, environment, alias, row)
            record(connection, project, environment, session["actor"], "app call started", alias,
                   row["version"], session["id"])

        try:
            call_sandbox(ADAPTERS[registered["adapter"]].upstream_scope, value)
        except SandboxFailure as error:
            with database(write=True) as connection:
                action = "app call outcome unknown" if error.reason == "outcome_unknown" else "app call failed"
                record(connection, project, environment, session["actor"], action, alias,
                       row["version"], session["id"])
            raise
        with database(write=True) as connection:
            record(connection, project, environment, session["actor"], "app call succeeded", alias,
                   row["version"], session["id"])
        return {"status": "ok"}

    @router.get(prefix + "/agent-capabilities", dependencies=[Depends(agent)])
    def capabilities(project: Slug, environment: Slug):
        with database() as connection:
            environment_access(connection, project, environment, "agent")
            return {"catalogue_check": credential_store.latest(connection, project, environment, "catalogue") is not None}

    @router.get(prefix + "/requests", dependencies=[Depends(owner)])
    def requests(project: Slug, environment: Slug):
        with database() as connection:
            environment_access(connection, project, environment, "owner")
            rows = connection.execute(
                """SELECT id, CASE WHEN state IN ('pending', 'approved') AND expires_at <= ?
                     THEN 'expired' WHEN failure_reason = 'outcome_unknown' THEN 'outcome_unknown'
                     ELSE state END AS state, expires_at, item, started_at, failure_reason FROM agent_requests
                   WHERE project = ? AND environment = ? ORDER BY expires_at DESC LIMIT 100""",
                (now(), project, environment),
            )
            return [dict(row) for row in rows]

    @router.post(prefix + "/requests", status_code=201, dependencies=[Depends(agent)])
    def request_catalogue(project: Slug, environment: Slug, body: CatalogueRequest | None = None):
        request_id = uuid4().hex
        expiry = now() + 300
        item = body.item if body else DEFAULT_ITEM
        with database(write=True) as connection:
            environment_access(connection, project, environment, "agent")
            if credential_store.latest(connection, project, environment, "catalogue") is None:
                raise HTTPException(409, "Catalogue credential is not configured")
            connection.execute(
                """INSERT INTO agent_requests (id, project, environment, state, expires_at, item)
                   VALUES (?, ?, ?, 'pending', ?, ?)""",
                (request_id, project, environment, expiry, item),
            )
            record(connection, project, environment, "agent", "approval requested", "catalogue", request_id=request_id)
        return {"id": request_id, "state": "pending", "expires_at": expiry, "item": item}

    @router.get(prefix + "/requests/{request_id}", dependencies=[Depends(agent)])
    def request_status(project: Slug, environment: Slug, request_id: str):
        with database() as connection:
            environment_access(connection, project, environment, "agent")
            return agent_execution.status(connection, project, environment, request_id)

    @router.put(prefix + "/requests/{request_id}", dependencies=[Depends(owner)])
    def decide(project: Slug, environment: Slug, request_id: str, body: Decision):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            request = agent_execution.status(connection, project, environment, request_id)
            if request["state"] != "pending":
                raise HTTPException(409, "Request is no longer pending")
            environment_access(connection, project, environment, "agent")
            connection.execute("UPDATE agent_requests SET state = ? WHERE id = ?", (body.state, request_id))
            record(connection, project, environment, "owner", body.state, "catalogue", request_id=request_id)
        return {"id": request_id, "state": body.state}

    @router.post(prefix + "/requests/{request_id}/reconcile", dependencies=[Depends(owner)])
    def reconcile_request(project: Slug, environment: Slug, request_id: str):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "owner")
            return agent_execution.reconcile(connection, project, environment, request_id)

    @router.post(prefix + "/requests/{request_id}/execute", dependencies=[Depends(agent)])
    def execute(project: Slug, environment: Slug, request_id: str):
        with database(write=True) as connection:
            environment_access(connection, project, environment, "agent")
            request = agent_execution.status(connection, project, environment, request_id)
            if request["state"] != "approved":
                raise HTTPException(409, "Request is not available for execution")
            row = credential_store.latest(connection, project, environment, "catalogue")
            if row is None:
                raise HTTPException(409, "Catalogue credential is not configured")
            value = credential_store.decrypt(project, environment, "catalogue", row)
            agent_execution.claim(connection, project, environment, request_id, row["version"])
        error = None
        availability = None
        try:
            availability = check_availability(request["item"], value)
        except HTTPException as exc:
            error = exc
        failure_reason = getattr(error, "reason", "not_sent") if error else None
        with database(write=True) as connection:
            agent_execution.complete(
                connection, project, environment, request_id, row["version"], availability, failure_reason,
            )
        if error:
            raise error
        return {"id": request_id, "state": "succeeded", "status": "ok",
                "item": request["item"], "availability": availability}

    return router
