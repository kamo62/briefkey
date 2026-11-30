"""Write and query project activity without exposing credential payloads."""

import json
import time
from typing import Annotated

from fastapi import HTTPException, Query
from pydantic import BaseModel

PAGE_SIZE = 50
EXPORT_LIMIT = 5000


class AuditFilters(BaseModel):
    actor: str | None = None
    action: str | None = None
    subject: str | None = None
    request_id: str | None = None
    from_time: int | None = None
    until_time: int | None = None


def audit_filters(
    actor: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    action: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    subject: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    request_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    from_time: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
    until_time: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
):
    if from_time is not None and until_time is not None and from_time >= until_time:
        raise HTTPException(422, "Activity end time must be after the start time")
    return AuditFilters(
        actor=actor, action=action, subject=subject, request_id=request_id,
        from_time=from_time, until_time=until_time,
    )


def record(connection, project, environment, actor, action, subject, version=None, request_id=None):
    connection.execute(
        """INSERT INTO workspace_events
           (project, environment, actor, action, subject, version, request_id, occurred_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (project, environment, actor, action, subject, version, request_id, int(time.time())),
    )


def select_events(connection, project, environment, filters, before, limit):
    clauses = ["project = ?", "environment = ?"]
    parameters = [project, environment]
    for clause, value in (
        ("actor = ?", filters.actor), ("action = ?", filters.action),
        ("subject = ?", filters.subject), ("request_id = ?", filters.request_id),
        ("occurred_at >= ?", filters.from_time), ("occurred_at < ?", filters.until_time),
        ("id < ?", before),
    ):
        if value is not None:
            clauses.append(clause)
            parameters.append(value)
    where = " AND ".join(clauses)
    rows = connection.execute(
        f"""SELECT id, project, environment, actor, action, subject, version, request_id, occurred_at
            FROM workspace_events WHERE {where} ORDER BY id DESC LIMIT ?""",
        (*parameters, limit),
    )
    return [dict(row) for row in rows]


def export_events(connection, project, environment, filters):
    rows = select_events(connection, project, environment, filters, None, EXPORT_LIMIT + 1)
    if len(rows) > EXPORT_LIMIT:
        raise HTTPException(409, "More than 5,000 events match. Narrow the activity filters.")
    return "".join(json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n" for row in rows)
