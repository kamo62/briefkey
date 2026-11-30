"""Read the value-free application selection checked into a project."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from client_api import slug


@dataclass(frozen=True)
class ProjectSelection:
    project: str
    environment: str
    application: str


MAX_MANIFEST_BYTES = 8192
FIELDS = {"project", "environment", "application"}


def read_manifest(path: Path) -> ProjectSelection:
    try:
        with path.open("rb") as stream:
            content = stream.read(MAX_MANIFEST_BYTES + 1)
    except OSError:
        raise ValueError("Could not read the Briefkey manifest") from None
    if len(content) > MAX_MANIFEST_BYTES:
        raise ValueError("The Briefkey manifest exceeds 8 KiB")
    try:
        document = tomllib.loads(content.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ValueError("The Briefkey manifest must be UTF-8 TOML") from None
    selection = document.get("briefkey")
    if set(document) != {"briefkey"} or not isinstance(selection, dict) or set(selection) != FIELDS:
        raise ValueError("The manifest must contain a [briefkey] table with project, environment and application")
    if not all(isinstance(value, str) for value in selection.values()):
        raise ValueError("Briefkey manifest values must be slugs")
    return ProjectSelection(**{key: slug(value) for key, value in selection.items()})
