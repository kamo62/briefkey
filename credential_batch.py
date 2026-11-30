"""Validate an atomic set of credential writes for one environment."""

from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from credential_store import check_write, write
from workspace_audit import record

MAX_BATCH = 50


class CredentialWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: SecretStr = Field(min_length=1, max_length=4096)
    expected_version: int = Field(ge=0, le=2147483646)
    description: str | None = Field(default=None, max_length=240)


class BatchEntry(CredentialWrite):
    alias: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")


class CredentialBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: Annotated[list[BatchEntry], Field(min_length=1, max_length=MAX_BATCH)]

    @model_validator(mode="after")
    def unique_aliases(self):
        aliases = [entry.alias for entry in self.entries]
        if len(aliases) != len(set(aliases)):
            raise ValueError("Credential aliases must be unique within the batch")
        return self


def inspect_batch(connection, project, environment, entries):
    changes = []
    for entry in entries:
        try:
            check_write(connection, project, environment, entry.alias, entry.expected_version)
        except HTTPException as error:
            raise HTTPException(error.status_code, f"{entry.alias}: {error.detail}") from None
        changes.append({
            "alias": entry.alias, "current_version": entry.expected_version,
            "next_version": entry.expected_version + 1,
        })
    return changes


def apply_batch(connection, project, environment, entries, timestamp, request_id):
    changes = inspect_batch(connection, project, environment, entries)
    for entry in entries:
        version = write(
            connection, project, environment, entry.alias, entry.value.get_secret_value(),
            entry.expected_version, entry.description, timestamp,
        )
        record(connection, project, environment, "owner", "credential version stored", entry.alias, version, request_id)
    return changes
