"""Synthetic development identities and one-time project invitations."""

import hashlib
import re
import secrets
from uuid import uuid4

from fastapi import HTTPException

INVITE_SECONDS = 900
IDENTITY_PATTERN = r"^dev_[0-9a-f]{32}$"


def is_developer(actor):
    return actor == "developer" or re.fullmatch(IDENTITY_PATTERN, actor) is not None


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def actor_from_header(connection, header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith("bk_dev_"):
        return None
    row = connection.execute(
        "SELECT id FROM local_accounts WHERE token_digest = ? AND disabled_at IS NULL", (token_digest(token),)
    ).fetchone()
    return row["id"] if row else None


def create_invite(connection, project, environment, display_name, can_reveal, timestamp):
    invite_id = uuid4().hex
    token = "bk_invite_" + secrets.token_urlsafe(32)
    expires_at = timestamp + INVITE_SECONDS
    connection.execute(
        """INSERT INTO workspace_invites
           (id, project, environment, display_name, token_digest, can_reveal, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (invite_id, project, environment, display_name, token_digest(token), can_reveal, expires_at),
    )
    return {"id": invite_id, "token": token, "expires_at": expires_at}


def list_invites(connection, project, environment, timestamp):
    rows = connection.execute(
        """SELECT id, display_name, can_reveal, expires_at FROM workspace_invites
           WHERE project = ? AND environment = ? AND accepted_by IS NULL
           AND revoked_at IS NULL AND expires_at > ?
           ORDER BY expires_at DESC, id LIMIT 100""",
        (project, environment, timestamp),
    )
    return [dict(row) for row in rows]


def revoke_invite(connection, project, environment, invite_id, timestamp):
    row = connection.execute(
        """UPDATE workspace_invites SET revoked_at = ?
           WHERE project = ? AND environment = ? AND id = ?
           AND accepted_by IS NULL AND revoked_at IS NULL AND expires_at > ?
           RETURNING id""",
        (timestamp, project, environment, invite_id, timestamp),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Active invitation not found")


def accept_invite(connection, token, timestamp):
    if not token.startswith("bk_invite_"):
        raise HTTPException(401, "Invitation is unavailable")
    invite = connection.execute(
        """SELECT id, project, environment, display_name, can_reveal FROM workspace_invites
           WHERE token_digest = ? AND accepted_by IS NULL
           AND revoked_at IS NULL AND expires_at > ?""",
        (token_digest(token), timestamp),
    ).fetchone()
    if invite is None:
        raise HTTPException(401, "Invitation is unavailable")
    actor = "dev_" + uuid4().hex
    account_token = "bk_dev_" + secrets.token_urlsafe(32)
    connection.execute(
        "INSERT INTO local_accounts (id, display_name, token_digest, created_at) VALUES (?, ?, ?, ?)",
        (actor, invite["display_name"], token_digest(account_token), timestamp),
    )
    connection.execute(
        "INSERT INTO workspace_members VALUES (?, ?, ?, ?)",
        (invite["project"], invite["environment"], actor, invite["can_reveal"]),
    )
    connection.execute("UPDATE workspace_invites SET accepted_by = ? WHERE id = ?", (actor, invite["id"]))
    return invite, actor, account_token



def directory(connection, after, limit):
    rows = connection.execute(
        """SELECT id, display_name, created_at, disabled_at FROM local_accounts
           WHERE CAST(? AS TEXT) IS NULL OR id > ?
           ORDER BY id LIMIT ?""",
        (after, after, limit),
    )
    return [dict(row) for row in rows]


def active_account(connection, actor):
    return connection.execute(
        "SELECT 1 FROM local_accounts WHERE id = ? AND disabled_at IS NULL", (actor,),
    ).fetchone() is not None


def disable_account(connection, actor, timestamp):
    if not active_account(connection, actor):
        raise HTTPException(404, "Active account not found")
    connection.execute("UPDATE local_accounts SET disabled_at = ? WHERE id = ?", (timestamp, actor))
    memberships = connection.execute(
        """DELETE FROM workspace_members WHERE actor = ? RETURNING project, environment""", (actor,),
    ).fetchall()
    return memberships
