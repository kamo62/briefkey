"""Versioned credential storage and encryption."""

import json
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException


@lru_cache(maxsize=1)
def keyring():
    try:
        return Fernet(os.environ["BRIEFKEY_VAULT_KEY"].encode())
    except (KeyError, ValueError) as error:
        raise HTTPException(503, "Configure a valid BRIEFKEY_VAULT_KEY") from error


def encrypt(project, environment, alias, version, value, *, cipher=None):
    payload = json.dumps([project, environment, alias, version, value]).encode()
    return (cipher or keyring()).encrypt(payload)


def decrypt(project, environment, alias, row, *, cipher=None):
    try:
        payload = json.loads((cipher or keyring()).decrypt(row["ciphertext"]))
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(503, "Credential cannot be decrypted") from None
    if (
        not isinstance(payload, list) or len(payload) != 5 or
        payload[:4] != [project, environment, alias, row["version"]] or
        not isinstance(payload[4], str)
    ):
        raise HTTPException(503, "Credential does not match its project location")
    return payload[4]


def metadata(connection, project, environment, alias):
    row = connection.execute(
        """SELECT alias, description, retired_at FROM credential_aliases
           WHERE project = ? AND environment = ? AND alias = ?""",
        (project, environment, alias),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Credential not found")
    return row


def latest(connection, project, environment, alias):
    return connection.execute(
        """SELECT v.version, v.ciphertext FROM credential_versions v
           JOIN credential_aliases a
             ON a.project = v.project AND a.environment = v.environment AND a.alias = v.alias
           WHERE v.project = ? AND v.environment = ? AND v.alias = ? AND a.retired_at IS NULL
           ORDER BY v.version DESC LIMIT 1""",
        (project, environment, alias),
    ).fetchone()


def listing(connection, project, environment, include_retired=False):
    rows = connection.execute(
        """SELECT a.alias, MAX(v.version) AS version, a.description, a.retired_at
           FROM credential_aliases a JOIN credential_versions v
             ON a.project = v.project AND a.environment = v.environment AND a.alias = v.alias
           WHERE a.project = ? AND a.environment = ? AND (? OR a.retired_at IS NULL)
           GROUP BY a.alias, a.description, a.retired_at ORDER BY a.alias""",
        (project, environment, include_retired),
    )
    return [dict(row) for row in rows]


def version_history(connection, project, environment, alias, before):
    metadata(connection, project, environment, alias)
    rows = connection.execute(
        """SELECT version, created_at, restored_from, source_environment, source_alias, source_version FROM credential_versions
           WHERE project = ? AND environment = ? AND alias = ? AND (CAST(? AS INTEGER) IS NULL OR version < ?)
           ORDER BY version DESC LIMIT 50""",
        (project, environment, alias, before, before),
    )
    result = []
    for row in rows:
        version = {key: row[key] for key in ("version", "created_at", "restored_from")}
        if row["source_environment"] is not None:
            version["promoted_from"] = {
                "environment": row["source_environment"], "alias": row["source_alias"],
                "version": row["source_version"],
            }
        result.append(version)
    return result


def check_write(connection, project, environment, alias, expected):
    row = connection.execute(
        """SELECT retired_at FROM credential_aliases
           WHERE project = ? AND environment = ? AND alias = ?""",
        (project, environment, alias),
    ).fetchone()
    if row is not None and row["retired_at"] is not None:
        raise HTTPException(409, "Reactivate the credential before rotating it")
    current = latest(connection, project, environment, alias)
    if (current["version"] if current else 0) != expected:
        raise HTTPException(409, "Credential version changed")
    return row


def write(connection, project, environment, alias, value, expected, description, timestamp):
    row = check_write(connection, project, environment, alias, expected)
    if row is None:
        connection.execute(
            "INSERT INTO credential_aliases VALUES (?, ?, ?, ?, NULL)",
            (project, environment, alias, description or ""),
        )
    elif description is not None:
        connection.execute(
            """UPDATE credential_aliases SET description = ?
               WHERE project = ? AND environment = ? AND alias = ?""",
            (description, project, environment, alias),
        )
    version = expected + 1
    ciphertext = encrypt(project, environment, alias, version, value)
    connection.execute(
        """INSERT INTO credential_versions
           (project, environment, alias, version, ciphertext, created_at, restored_from)
           VALUES (?, ?, ?, ?, ?, ?, NULL)""",
        (project, environment, alias, version, ciphertext, timestamp),
    )
    return version


def restore(connection, project, environment, alias, source_version, expected, timestamp):
    current = latest(connection, project, environment, alias)
    if current is None or current["version"] != expected:
        raise HTTPException(409, "Credential is retired or its version changed")
    if source_version >= expected:
        raise HTTPException(409, "Select an older version to restore")
    source = connection.execute(
        """SELECT version, ciphertext FROM credential_versions
           WHERE project = ? AND environment = ? AND alias = ? AND version = ?""",
        (project, environment, alias, source_version),
    ).fetchone()
    if source is None:
        raise HTTPException(404, "Version not found")
    value = decrypt(project, environment, alias, source)
    version = write(connection, project, environment, alias, value, expected, None, timestamp)
    connection.execute(
        """UPDATE credential_versions SET restored_from = ?
           WHERE project = ? AND environment = ? AND alias = ? AND version = ?""",
        (source_version, project, environment, alias, version),
    )
    return version


def promote(connection, project, environment, alias, source, target, timestamp):
    if target.environment == environment:
        raise HTTPException(422, "Choose a different environment")
    current = latest(connection, project, environment, alias)
    if current is None:
        raise HTTPException(404, "Active source credential not found")
    if current["version"] != source:
        raise HTTPException(409, "Source credential version changed")
    value = decrypt(project, environment, alias, current)
    version = write(
        connection, project, target.environment, target.alias,
        value, target.expected_version, None, timestamp,
    )
    connection.execute(
        """UPDATE credential_versions
           SET source_environment = ?, source_alias = ?, source_version = ?
           WHERE project = ? AND environment = ? AND alias = ? AND version = ?""",
        (environment, alias, source, project, target.environment, target.alias, version),
    )
    return version


def set_retired(connection, project, environment, alias, retired, timestamp):
    row = metadata(connection, project, environment, alias)
    if (row["retired_at"] is not None) == retired:
        return False
    connection.execute(
        """UPDATE credential_aliases SET retired_at = ?
           WHERE project = ? AND environment = ? AND alias = ?""",
        (timestamp if retired else None, project, environment, alias),
    )
    return True
