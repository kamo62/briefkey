"""Project-scoped credentials for a compatible local HTTP application."""

import hashlib
import secrets
from uuid import uuid4

from fastapi import HTTPException

SESSION_SECONDS = 900


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def bearer(header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith("bk_app_"):
        raise HTTPException(401, "Application session token required")
    return digest(token)


def create(connection, project, environment, application, actor, timestamp):
    token = "bk_app_" + secrets.token_urlsafe(32)
    session_id = uuid4().hex
    expires_at = timestamp + SESSION_SECONDS
    connection.execute(
        """INSERT INTO app_sessions (id, digest, project, environment, application, actor, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (session_id, digest(token), project, environment, application, actor, expires_at),
    )
    return {"id": session_id, "token": token, "expires_at": expires_at}


def active(connection, project, environment, application, actor, timestamp):
    rows = connection.execute(
        """SELECT id, actor, expires_at FROM app_sessions
           WHERE project = ? AND environment = ? AND application = ? AND (? = 'owner' OR actor = ?)
           AND revoked_at IS NULL AND expires_at > ?
           ORDER BY expires_at DESC, id LIMIT 100""",
        (project, environment, application, actor, actor, timestamp),
    )
    return [dict(row) for row in rows]


def revoke(connection, project, environment, application, actor, session_id, timestamp):
    row = connection.execute(
        """UPDATE app_sessions SET revoked_at = ?
           WHERE project = ? AND environment = ? AND application = ? AND id = ?
           AND (? = 'owner' OR actor = ?) AND revoked_at IS NULL AND expires_at > ?
           RETURNING id""",
        (timestamp, project, environment, application, session_id, actor, actor, timestamp),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Active application session not found")
    return row["id"]


def revoke_member(connection, project, environment, actor, timestamp):
    return connection.execute(
        """UPDATE app_sessions SET revoked_at = ?
           WHERE project = ? AND environment = ? AND (CAST(? AS TEXT) IS NULL OR actor = ?)
           AND revoked_at IS NULL AND expires_at > ? RETURNING id, application""",
        (timestamp, project, environment, actor, actor, timestamp),
    ).fetchall()


def revoke_application(connection, project, environment, application, timestamp, actor=None):
    return connection.execute(
        """UPDATE app_sessions SET revoked_at = ?
           WHERE project = ? AND environment = ? AND application = ?
           AND (CAST(? AS TEXT) IS NULL OR actor = ?) AND revoked_at IS NULL AND expires_at > ? RETURNING id""",
        (timestamp, project, environment, application, actor, actor, timestamp),
    ).fetchall()


def authorise(connection, project, environment, application, authorization, timestamp):
    grant_digest = bearer(authorization)
    row = connection.execute(
        """SELECT actor, id FROM app_sessions
           WHERE project = ? AND environment = ? AND application = ? AND digest = ?
           AND revoked_at IS NULL AND expires_at > ?""",
        (project, environment, application, grant_digest, timestamp),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "Application session is invalid, expired or revoked")
    return row
