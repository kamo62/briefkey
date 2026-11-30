"""Durable state transitions for the approved catalogue operation."""

import time

from fastapi import HTTPException

from workspace_audit import record

RECONCILE_AFTER_SECONDS = 30
DETAIL_COLUMNS = "id, state, expires_at, item, availability, started_at, finished_at, failure_reason"


def status(connection, project, environment, request_id):
    row = connection.execute(
        f"""SELECT {DETAIL_COLUMNS} FROM agent_requests
            WHERE project = ? AND environment = ? AND id = ?""",
        (project, environment, request_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Request not found")
    result = dict(row)
    if result["state"] in ("pending", "approved") and result["expires_at"] <= int(time.time()):
        result["state"] = "expired"
    if result["state"] == "failed" and result["failure_reason"] == "outcome_unknown":
        result["state"] = "outcome_unknown"
    return result


def claim(connection, project, environment, request_id, credential_version):
    claimed = connection.execute(
        """UPDATE agent_requests SET state = 'executing', started_at = ?
           WHERE project = ? AND environment = ? AND id = ?
           AND state = 'approved' AND expires_at > ?
           RETURNING id""",
        (int(time.time()), project, environment, request_id, int(time.time())),
    ).fetchone()
    if claimed is None:
        raise HTTPException(409, "Request is not available for execution")
    record(connection, project, environment, "agent", "operation started", "catalogue", credential_version, request_id)


def complete(connection, project, environment, request_id, version, availability, failure_reason):
    state = "failed" if failure_reason else "succeeded"
    updated = connection.execute(
        """UPDATE agent_requests SET state = ?, availability = ?, failure_reason = ?, finished_at = ?
           WHERE id = ? AND project = ? AND environment = ? AND state = 'executing'""",
        (state, availability, failure_reason, int(time.time()), request_id, project, environment),
    ).rowcount
    if not updated:
        raise HTTPException(409, "Execution was already reconciled. Check its recorded status.")
    action = "operation outcome unknown" if failure_reason == "outcome_unknown" else state
    record(connection, project, environment, "agent", action, "catalogue", version, request_id)


def reconcile(connection, project, environment, request_id):
    request = status(connection, project, environment, request_id)
    if request["state"] == "outcome_unknown":
        return request
    # Older rows have no start timestamp if the legacy audit event was unavailable.
    eligible_at = (request["started_at"] or request["expires_at"]) + RECONCILE_AFTER_SECONDS
    if request["state"] != "executing" or eligible_at > int(time.time()):
        raise HTTPException(409, "Request is not eligible for outcome reconciliation")
    connection.execute(
        """UPDATE agent_requests SET state = 'failed', failure_reason = 'outcome_unknown', finished_at = ?
           WHERE id = ? AND state = 'executing'""",
        (int(time.time()), request_id),
    )
    record(connection, project, environment, "owner", "operation outcome unknown", "catalogue", request_id=request_id)
    return status(connection, project, environment, request_id)
