"""Registration for fixed sandbox HTTP contracts."""

from fastapi import HTTPException

import credential_store
from application_contracts import DEFAULT_APPLICATION


def registered(connection, project, environment, application):
    if application == DEFAULT_APPLICATION:
        return {
            "slug": DEFAULT_APPLICATION, "name": "Payments", "adapter": "payments",
            "alias": "payments", "disabled_at": None, "restricted": False,
        }
    row = connection.execute(
        """SELECT slug, name, adapter, alias, disabled_at, restricted FROM applications
           WHERE project = ? AND environment = ? AND slug = ?""",
        (project, environment, application),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Application not found")
    return dict(row)


def list_applications(connection, project, environment, actor):
    rows = connection.execute(
        """SELECT a.slug, a.name, a.adapter, a.alias, a.disabled_at, a.restricted, c.retired_at
           FROM applications a JOIN credential_aliases c
             ON c.project = a.project AND c.environment = a.environment AND c.alias = a.alias
           WHERE a.project = ? AND a.environment = ?
           AND (? = 'owner' OR NOT a.restricted OR EXISTS (
               SELECT 1 FROM application_access g WHERE g.project = a.project
               AND g.environment = a.environment AND g.application = a.slug AND g.actor = ?
           )) ORDER BY a.slug""",
        (project, environment, actor, actor),
    )
    result = []
    for row in rows:
        usable = row["disabled_at"] is None and row["retired_at"] is None
        if actor == "owner" or usable:
            result.append({**dict(row), "available": usable})
    default = credential_store.latest(connection, project, environment, "payments")
    if default is not None:
        result.insert(0, {**registered(connection, project, environment, DEFAULT_APPLICATION), "available": True})
    return result


def register(connection, project, environment, slug, name, adapter, alias, restricted):
    if slug == DEFAULT_APPLICATION:
        raise HTTPException(409, "The payments application slug is reserved")
    if not name.strip():
        raise HTTPException(422, "Application name required")
    if credential_store.latest(connection, project, environment, alias) is None:
        raise HTTPException(409, "Configure an active credential before registering the application")
    inserted = connection.execute(
        """INSERT INTO applications (project, environment, slug, name, adapter, alias, restricted)
           VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
        (project, environment, slug, name.strip(), adapter, alias, restricted),
    ).rowcount
    if not inserted:
        raise HTTPException(409, "Application already exists")
    return registered(connection, project, environment, slug)


def set_disabled(connection, project, environment, application, disabled, timestamp):
    if application == DEFAULT_APPLICATION:
        raise HTTPException(409, "Manage the built-in payments application through its credential")
    row = registered(connection, project, environment, application)
    if not disabled and credential_store.latest(connection, project, environment, row["alias"]) is None:
        raise HTTPException(409, "Reactivate the credential before enabling the application")
    if (row["disabled_at"] is not None) == disabled:
        return False
    connection.execute(
        """UPDATE applications SET disabled_at = ? WHERE project = ? AND environment = ? AND slug = ?""",
        (timestamp if disabled else None, project, environment, application),
    )
    return True


def for_credential(connection, project, environment, alias):
    rows = connection.execute(
        "SELECT slug FROM applications WHERE project = ? AND environment = ? AND alias = ?",
        (project, environment, alias),
    )
    names = [row["slug"] for row in rows]
    return [DEFAULT_APPLICATION, *names] if alias == "payments" else names




def require_access(connection, project, environment, application, actor):
    if actor == "owner" or not application["restricted"]:
        return
    row = connection.execute(
        """SELECT 1 FROM application_access
           WHERE project = ? AND environment = ? AND application = ? AND actor = ?""",
        (project, environment, application["slug"], actor),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Application not found")


def access_list(connection, project, environment, application):
    rows = connection.execute(
        """SELECT m.actor, COALESCE(a.display_name, m.actor) AS display_name,
                  CASE WHEN g.actor IS NULL THEN FALSE ELSE TRUE END AS allowed
           FROM workspace_members m
           LEFT JOIN local_accounts a ON a.id = m.actor
           LEFT JOIN application_access g ON g.project = m.project AND g.environment = m.environment
                AND g.actor = m.actor AND g.application = ?
           WHERE m.project = ? AND m.environment = ? AND m.actor != 'agent'
           ORDER BY m.actor LIMIT 100""",
        (application, project, environment),
    )
    return [dict(row) for row in rows]


def set_access(connection, project, environment, application, actor, enabled):
    if not registered(connection, project, environment, application)["restricted"]:
        raise HTTPException(409, "Application access is open to its environment members")
    if actor == "agent" or not connection.execute(
        """SELECT 1 FROM workspace_members WHERE project = ? AND environment = ? AND actor = ?""",
        (project, environment, actor),
    ).fetchone():
        raise HTTPException(404, "Developer membership not found")
    if enabled:
        changed = connection.execute(
            """INSERT INTO application_access (project, environment, application, actor)
               VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (project, environment, application, actor),
        )
    else:
        changed = connection.execute(
            """DELETE FROM application_access
               WHERE project = ? AND environment = ? AND application = ? AND actor = ?""",
            (project, environment, application, actor),
        )
    return bool(changed.rowcount)
