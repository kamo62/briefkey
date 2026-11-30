"""Create, inspect or restore a bounded encrypted Briefkey backup."""

import argparse
import base64
import binascii
import json
import os
import time
from pathlib import Path

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import LargeBinary, func, select
from sqlalchemy.exc import SQLAlchemyError

from credential_store import decrypt, keyring
from database_transfer import (
    BATCH_SIZE, TABLES, TransferError, ensure_empty, prepare_row, reflect_tables, sync_audit_sequences,
)
from recovery_access import read_inventory, reconcile_inventory
from storage import check_revision, database_url, lock_writes, make_engine, schema_heads

FORMAT = "briefkey-backup-v1"
MAX_PAYLOAD = 48 * 1024 * 1024
MAX_BACKUP = 65 * 1024 * 1024


def backup_key():
    try:
        return keyring()
    except HTTPException:
        raise TransferError("Configure a valid BRIEFKEY_VAULT_KEY before using backups") from None


def encode_row(table, row):
    result = dict(row)
    for column in table.columns:
        if isinstance(column.type, LargeBinary):
            result[column.name] = base64.b64encode(result[column.name]).decode("ascii")
    return result


def decode_row(table, row):
    if not isinstance(row, dict) or set(row) != set(table.columns.keys()):
        raise TransferError(f"Unexpected row shape for {table.name}")
    result = dict(row)
    for column in table.columns:
        if isinstance(column.type, LargeBinary):
            try:
                result[column.name] = base64.b64decode(result[column.name], validate=True)
            except (TypeError, ValueError, binascii.Error):
                raise TransferError(f"Invalid binary field in {table.name}") from None
    if table.name == "credential_versions":
        try:
            decrypt(result["project"], result["environment"], result["alias"], result)
        except HTTPException:
            raise TransferError("Backup contains an unreadable credential") from None
    return result


def snapshot(engine):
    encoder = json.JSONEncoder(ensure_ascii=True, separators=(",", ":"))
    manifest = {
        "format": FORMAT,
        "revision": sorted(schema_heads()),
        "created_at": int(time.time()),
    }
    result = bytearray(encoder.encode(manifest)[:-1].encode("ascii") + b',"tables":{')
    with engine.begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN")
        else:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        check_revision(connection)
        tables = reflect_tables(connection)
        for index, name in enumerate(TABLES):
            if index:
                result.extend(b",")
            result.extend(encoder.encode(name).encode("ascii") + b":[")
            table = tables[name]
            rows = connection.execute(select(table).order_by(*table.primary_key.columns)).mappings()
            for row_index, row in enumerate(rows):
                if row_index:
                    result.extend(b",")
                result.extend(encoder.encode(encode_row(table, row)).encode("ascii"))
                if len(result) > MAX_PAYLOAD:
                    raise TransferError("Backup exceeded its size limit. Use the database's native backup tool.")
            result.extend(b"]")
    result.extend(b"}}")
    return bytes(result)


def write_backup(path, target_url):
    cipher = backup_key()
    engine = make_engine(target_url, migration=True)
    try:
        backup = cipher.encrypt(snapshot(engine))
    finally:
        engine.dispose()
    created = False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(backup)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise TransferError("Backup destination already exists") from None
    except OSError:
        if created:
            path.unlink(missing_ok=True)
        raise TransferError("Could not write the backup") from None


def read_backup(path):
    with path.open("rb") as stream:
        encrypted = stream.read(MAX_BACKUP + 1)
    if len(encrypted) > MAX_BACKUP:
        raise TransferError("Backup file exceeds the supported size")
    try:
        raw = backup_key().decrypt(encrypted)
        document = json.loads(raw)
    except (InvalidToken, ValueError):
        raise TransferError("Backup integrity check failed. Check the file and vault key.") from None
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise TransferError("Unsupported backup format")
    if document.get("revision") != sorted(schema_heads()):
        raise TransferError("Run the Briefkey version that matches the backup schema")
    tables = document.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(TABLES) or not all(
        isinstance(rows, list) for rows in tables.values()
    ):
        raise TransferError("Backup data does not match the expected tables")
    return document


def restore_backup(document, target_url, inventory=None):
    engine = make_engine(target_url, migration=True)
    counts = {}
    reconciled = None
    try:
        with engine.begin() as connection:
            lock_writes(connection)
            check_revision(connection)
            tables = reflect_tables(connection)
            ensure_empty(connection, tables)
            timestamp = int(time.time())
            for name in TABLES:
                table = tables[name]
                rows = document["tables"][name]
                revoked = 0
                for offset in range(0, len(rows), BATCH_SIZE):
                    batch = []
                    for value in rows[offset:offset + BATCH_SIZE]:
                        row = decode_row(table, value)
                        revoked += prepare_row(name, row, timestamp)
                        batch.append(row)
                    connection.execute(table.insert(), batch)
                if connection.scalar(select(func.count()).select_from(table)) != len(rows):
                    raise TransferError(f"Unexpected row count for {name}")
                counts[name] = {"rows": len(rows), "revoked": revoked}
            if connection.dialect.name == "postgresql":
                sync_audit_sequences(connection, tables)
            if inventory is not None:
                reconciled = reconcile_inventory(connection, tables, inventory)
    finally:
        engine.dispose()
    return counts, reconciled


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "inspect", "restore"):
        command = commands.add_parser(name)
        command.add_argument("path", type=Path)
        if name == "restore":
            command.add_argument("--access-inventory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "create":
            write_backup(args.path, database_url())
            print(json.dumps({"status": "created"}))
            return
        document = read_backup(args.path)
        if args.command == "inspect":
            report = {
                "created_at": document["created_at"], "revision": document["revision"],
                "tables": {name: len(rows) for name, rows in document["tables"].items()},
            }
        else:
            inventory = read_inventory(args.access_inventory) if args.access_inventory else None
            tables, reconciled = restore_backup(document, database_url(), inventory)
            report = {"status": "restored", "tables": tables}
            if reconciled is not None:
                report["access_reconciliation"] = reconciled
        print(json.dumps(report, indent=2))
    except (OSError, SQLAlchemyError):
        parser.exit(1, "Backup operation failed. Check the file and database configuration.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
