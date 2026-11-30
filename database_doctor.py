"""Check the selected database and its ability to serve stored credentials."""

import argparse
import json
import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from agent_execution import RECONCILE_AFTER_SECONDS
from credential_store import decrypt
from database_backup import backup_key
from database_transfer import BATCH_SIZE, reflect_tables
from storage import check_revision, database_url, make_engine, schema_heads


def credential_health(connection, tables, cipher):
    aliases = tables["credential_aliases"]
    versions = tables["credential_versions"]
    same_alias = (
        (aliases.c.project == versions.c.project)
        & (aliases.c.environment == versions.c.environment)
        & (aliases.c.alias == versions.c.alias)
    )
    matched = aliases.outerjoin(versions, same_alias)
    missing_versions = connection.scalar(
        select(func.count()).select_from(matched).where(versions.c.version.is_(None)),
    )
    reversed_match = versions.outerjoin(aliases, same_alias)
    orphaned_versions = connection.scalar(
        select(func.count()).select_from(reversed_match).where(aliases.c.alias.is_(None)),
    )
    results = connection.execute(select(versions)).mappings()
    checked = invalid = 0
    for partition in results.partitions(BATCH_SIZE):
        for row in partition:
            checked += 1
            try:
                decrypt(row["project"], row["environment"], row["alias"], row, cipher=cipher)
            except HTTPException:
                invalid += 1
    return {
        "credential_versions_checked": checked,
        "unreadable_versions": invalid,
        "aliases_without_versions": missing_versions,
        "versions_without_aliases": orphaned_versions,
    }


def access_health(connection, tables):
    memberships = tables["workspace_members"]
    accounts = tables["local_accounts"]
    missing_identity = memberships.outerjoin(accounts, memberships.c.actor == accounts.c.id)
    invalid_membership = connection.scalar(
        select(func.count()).select_from(missing_identity).where(
            memberships.c.actor.not_in(("developer", "agent")),
            accounts.c.id.is_(None) | accounts.c.disabled_at.is_not(None),
        ),
    )
    requests = tables["agent_requests"]
    older_than = int(time.time()) - RECONCILE_AFTER_SECONDS
    interrupted_requests = connection.scalar(
        select(func.count()).select_from(requests).where(
            requests.c.state == "executing",
            func.coalesce(requests.c.started_at, requests.c.expires_at) <= older_than,
        ),
    )
    return {
        "memberships_without_active_account": invalid_membership,
        "requests_requiring_reconciliation": interrupted_requests,
    }


def verify(url):
    engine = make_engine(url, migration=True)
    try:
        with engine.begin() as connection:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN")
                constraints = len(connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall())
            else:
                connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                constraints = 0
            check_revision(connection)
            tables = reflect_tables(connection)
            credential_checks = credential_health(connection, tables, backup_key())
            access_checks = access_health(connection, tables)
            problems = {
                "foreign_key_violations": constraints,
                "unreadable_versions": credential_checks.pop("unreadable_versions"),
                "aliases_without_versions": credential_checks.pop("aliases_without_versions"),
                "versions_without_aliases": credential_checks.pop("versions_without_aliases"),
                **access_checks,
            }
            return {
                "backend": connection.dialect.name,
                "revision": sorted(schema_heads()),
                "status": "needs_attention" if any(problems.values()) else "ok",
                "checked": {
                    "tables": len(tables), **credential_checks,
                },
                "findings": problems,
            }
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        result = verify(database_url())
    except SQLAlchemyError:
        parser.exit(1, "Database verification could not run. Check connectivity and migrate the selected database.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))
    return 2 if result["status"] == "needs_attention" else 0


if __name__ == "__main__":
    raise SystemExit(main())
