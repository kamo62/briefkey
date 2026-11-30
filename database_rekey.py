"""Verify or rotate the vault key for every stored credential version."""

import argparse
import json
import os
import secrets

from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from credential_store import decrypt, encrypt
from database_backup import backup_key
from database_transfer import BATCH_SIZE, TransferError, reflect_tables
from storage import check_revision, database_url, lock_writes, make_engine


def replacement_key():
    existing = os.getenv("BRIEFKEY_VAULT_KEY", "")
    replacement = os.getenv("BRIEFKEY_NEW_VAULT_KEY", "")
    try:
        cipher = Fernet(replacement.encode())
    except ValueError:
        raise TransferError("Configure a valid BRIEFKEY_NEW_VAULT_KEY") from None
    if secrets.compare_digest(existing.encode(), replacement.encode()):
        raise TransferError("The replacement vault key must be different")
    return cipher


def rekey(url, *, apply=False):
    old_cipher = backup_key()
    new_cipher = replacement_key() if apply else None
    engine = make_engine(url, migration=True)
    try:
        with engine.begin() as connection:
            lock_writes(connection)
            check_revision(connection)
            table = reflect_tables(connection)["credential_versions"]
            total = connection.scalar(select(func.count()).select_from(table))
            rows = connection.execute(select(table).order_by(*table.primary_key.columns)).mappings()
            processed = 0
            for partition in rows.partitions(BATCH_SIZE):
                for row in partition:
                    scope = (row["project"], row["environment"], row["alias"])
                    try:
                        value = decrypt(*scope, row, cipher=old_cipher)
                    except HTTPException:
                        raise TransferError("An existing credential failed authentication. No key change committed.") from None
                    if new_cipher is not None:
                        new_blob = encrypt(*scope, row["version"], value, cipher=new_cipher)
                        for_new_key = {"version": row["version"], "ciphertext": new_blob}
                        if decrypt(*scope, for_new_key, cipher=new_cipher) != value:
                            raise TransferError("A replacement credential failed verification")
                        updated = connection.execute(
                            table.update().where(
                                table.c.project == row["project"],
                                table.c.environment == row["environment"],
                                table.c.alias == row["alias"],
                                table.c.version == row["version"],
                            ).values(ciphertext=new_blob),
                        ).rowcount
                        if updated != 1:
                            raise TransferError("A credential changed while keys were being rotated")
                    processed += 1
            if processed != total:
                raise TransferError("The number of processed versions changed unexpectedly")
    finally:
        engine.dispose()
    return processed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Replace stored ciphertext using BRIEFKEY_NEW_VAULT_KEY")
    args = parser.parse_args()
    try:
        count = rekey(database_url(), apply=args.apply)
    except SQLAlchemyError:
        parser.exit(1, "Key rotation failed. Check the database connection and schema.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({"status": "rotated" if args.apply else "verified", "versions": count}))


if __name__ == "__main__":
    main()
