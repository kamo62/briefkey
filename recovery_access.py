"""Reconcile restored permissions against a current access inventory."""

import argparse
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from database_transfer import TransferError, reflect_tables
from storage import Database, check_revision, database_url, make_engine
from workspace_audit import record

SLUG = r"^[a-z][a-z0-9-]{0,47}$"
ACTOR = r"^(developer|agent|dev_[0-9a-f]{32})$"
ACCOUNT = r"^dev_[0-9a-f]{32}$"
MAX_INVENTORY = 8 * 1024 * 1024


class Membership(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = Field(pattern=SLUG)
    environment: str = Field(pattern=SLUG)
    actor: str = Field(pattern=ACTOR)
    can_reveal: bool


class Permission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = Field(pattern=SLUG)
    environment: str = Field(pattern=SLUG)
    application: str = Field(pattern=SLUG)
    actor: str = Field(pattern=ACTOR)


class Inventory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["briefkey-access-v1"]
    created_at: int = Field(ge=0)
    accounts: list[Annotated[str, Field(pattern=ACCOUNT)]]
    memberships: list[Membership]
    applications: list[Permission]

    @model_validator(mode="after")
    def validate_unique_permissions(self):
        groups = [
            self.accounts,
            [(row.project, row.environment, row.actor) for row in self.memberships],
            [(row.project, row.environment, row.application, row.actor) for row in self.applications],
        ]
        if any(len(group) != len(set(group)) for group in groups):
            raise ValueError("Access inventory contains duplicate IDs")
        return self


def read_inventory(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_INVENTORY + 1)
        if len(raw) > MAX_INVENTORY:
            raise TransferError("Access inventory exceeded its size limit")
        return Inventory.model_validate_json(raw)
    except (OSError, ValidationError):
        raise TransferError("Access inventory could not be read or has invalid entries") from None


def export_inventory(url):
    engine = make_engine(url, migration=True)
    try:
        with engine.begin() as connection:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN")
            else:
                connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            check_revision(connection)
            tables = reflect_tables(connection)
            accounts = tables["local_accounts"]
            payload = {"format": "briefkey-access-v1", "created_at": int(time.time())}
            payload["accounts"] = list(connection.scalars(
                select(accounts.c.id).where(accounts.c.disabled_at.is_(None)).order_by(accounts.c.id),
            ))
            for key, name in (("memberships", "workspace_members"), ("applications", "application_access")):
                table = tables[name]
                rows = connection.execute(select(table).order_by(*table.primary_key.columns)).mappings()
                payload[key] = [dict(row) for row in rows]
            try:
                return Inventory.model_validate(payload)
            except ValidationError:
                raise TransferError("Database access inventory contains unsupported entries") from None
    finally:
        engine.dispose()


def reconcile_inventory(connection, tables, inventory):
    memberships = {(row.project, row.environment, row.actor): row.can_reveal for row in inventory.memberships}
    permissions = {(row.project, row.environment, row.application, row.actor) for row in inventory.applications}
    current_accounts = set(inventory.accounts)
    accounts = tables["local_accounts"]
    disabled = []
    timestamp = int(time.time())
    for actor in connection.scalars(select(accounts.c.id).where(accounts.c.disabled_at.is_(None))).all():
        if actor not in current_accounts:
            connection.execute(accounts.update().where(accounts.c.id == actor).values(disabled_at=timestamp))
            disabled.append(actor)
    current_accounts.difference_update(connection.scalars(
        select(accounts.c.id).where(accounts.c.disabled_at.is_not(None)),
    ).all())

    counts = {"accounts_disabled": len(disabled), "memberships_removed": 0, "reveal_removed": 0,
              "application_access_removed": 0}
    access = tables["application_access"]
    for row in connection.execute(select(access)).mappings().all():
        key = (row["project"], row["environment"], row["application"], row["actor"])
        if key not in permissions:
            connection.execute(access.delete().where(*(access.c[name] == value for name, value in row.items())))
            counts["application_access_removed"] += 1
    members = tables["workspace_members"]
    audit = Database(connection)
    for row in connection.execute(select(members)).mappings().all():
        key = (row["project"], row["environment"], row["actor"])
        project, environment, actor = key
        where = (members.c.project == project, members.c.environment == environment, members.c.actor == actor)
        if key not in memberships or (actor.startswith("dev_") and actor not in current_accounts):
            connection.execute(members.delete().where(*where))
            record(audit, project, environment, "operator", "restore membership removed", actor)
            counts["memberships_removed"] += 1
        elif row["can_reveal"] and not memberships[key]:
            connection.execute(members.update().where(*where).values(can_reveal=False))
            record(audit, project, environment, "operator", "restore reveal removed", actor)
            counts["reveal_removed"] += 1
    connection.execute(tables["members"].delete())
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New file for the current access inventory")
    args = parser.parse_args()
    try:
        inventory = export_inventory(database_url())
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(inventory.model_dump_json(indent=2) + "\n")
    except (SQLAlchemyError, OSError):
        parser.exit(1, "Access inventory could not be exported. Check the database and output path.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
