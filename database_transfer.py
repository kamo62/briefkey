"""Copy a stopped Briefkey SQLite installation into an empty enterprise database."""

import argparse
import json
import time
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import MetaData, func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

from credential_store import decrypt
from storage import check_revision, database_url, lock_writes, make_engine

BATCH_SIZE = 250
TABLES = (
    "projects", "environments", "local_accounts", "workspace_members",
    "credential_aliases", "credential_versions", "applications", "application_access", "workspace_invites",
    "app_sessions", "agent_requests", "members", "grants", "activity",
    "workspace_events",
)
AUDIT_TABLES = ("activity", "workspace_events")


class TransferError(RuntimeError):
    pass


def source_url(path):
    return URL.create("sqlite", database=path.as_uri(), query={"mode": "ro", "uri": "true"})


def reflect_tables(connection):
    metadata = MetaData()
    metadata.reflect(bind=connection, only=TABLES)
    return metadata.tables


def copy_table(source, target, source_table, target_table, *, apply, timestamp):
    if source_table.columns.keys() != target_table.columns.keys():
        raise TransferError(f"Column mismatch for {source_table.name}")
    rows = source.execute(select(source_table).order_by(*source_table.primary_key.columns)).mappings()
    count = 0
    revocations = 0
    for partition in rows.partitions(BATCH_SIZE):
        batch = []
        for source_row in partition:
            row = dict(source_row)
            if source_table.name == "credential_versions":
                try:
                    decrypt(row["project"], row["environment"], row["alias"], row)
                except HTTPException:
                    raise TransferError("A source credential cannot be decrypted with BRIEFKEY_VAULT_KEY") from None
            revocations += prepare_row(source_table.name, row, timestamp)
            batch.append(row)
        if apply:
            target.execute(target_table.insert(), batch)
        count += len(batch)
    if apply and target.scalar(select(func.count()).select_from(target_table)) != count:
        raise TransferError(f"Row count mismatch for {source_table.name}")
    return {"rows": count, "revoked": revocations}


def prepare_row(table, row, timestamp):
    if table == "agent_requests":
        if row["state"] in {"approved", "pending"}:
            row["state"] = "revoked"
            return 1
    elif table in {"grants", "app_sessions", "workspace_invites"}:
        already_consumed = (
            (table == "grants" and row["used_at"] is not None)
            or (table == "workspace_invites" and row["accepted_by"] is not None)
        )
        if row["revoked_at"] is None and not already_consumed:
            row["revoked_at"] = timestamp
            return 1
    return 0


def ensure_empty(connection, tables):
    for table in tables.values():
        primary_column = next(iter(table.primary_key.columns))
        if connection.scalar(select(primary_column).limit(1)) is not None:
            raise TransferError(f"Target must be empty. Found existing rows in {table.name}")


def sync_audit_sequences(target, tables):
    for name in AUDIT_TABLES:
        maximum = target.scalar(select(func.max(tables[name].c.id)))
        if maximum is not None:
            target.execute(
                text("SELECT setval(pg_get_serial_sequence(:name, 'id'), :last)"),
                {"name": name, "last": maximum},
            )


def transfer(path, target_url, *, apply=False):
    if target_url.get_backend_name() != "postgresql":
        raise TransferError("Select enterprise mode to transfer into PostgreSQL")
    if not path.is_file():
        raise TransferError("The SQLite source file does not exist")
    source_engine = make_engine(source_url(path), migration=True)
    target_engine = make_engine(target_url, migration=True)
    try:
        with source_engine.begin() as source, target_engine.begin() as target:
            source.exec_driver_sql("BEGIN")
            lock_writes(target)
            check_revision(source)
            check_revision(target)
            if source.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise TransferError("The SQLite source contains invalid references")
            source_tables = reflect_tables(source)
            target_tables = reflect_tables(target)
            ensure_empty(target, target_tables)
            timestamp = int(time.time())
            report = {
                name: copy_table(
                    source, target, source_tables[name], target_tables[name],
                    apply=apply, timestamp=timestamp,
                )
                for name in TABLES
            }
            if apply:
                sync_audit_sequences(target, target_tables)
    except SQLAlchemyError:
        raise TransferError("Database transfer failed. Check both schemas and the PostgreSQL connection.") from None
    finally:
        source_engine.dispose()
        target_engine.dispose()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Path to the migrated source database")
    parser.add_argument("--apply", action="store_true", help="Write to the empty PostgreSQL target")
    args = parser.parse_args()
    try:
        report = transfer(args.source.resolve(), database_url(), apply=args.apply)
    except (RuntimeError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({"mode": "applied" if args.apply else "check", "tables": report}, indent=2))


if __name__ == "__main__":
    main()
