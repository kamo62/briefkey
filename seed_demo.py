"""Populate a new loopback demo project using the public workspace API."""

import argparse
import getpass
import json
import os
from pathlib import Path

from client_api import Broker, BrokerError, slug, workspace_path
from demo_credentials import CREDENTIALS

DEMO_NAME = "Briefkey sandbox"
DEMO_PROJECT = "briefkey-demo"
DEMO_ENVIRONMENT = "dev"
NOTIFICATIONS = {
    "slug": "merchant-notifications",
    "name": "Merchant notifications",
    "adapter": "notifications",
    "alias": "notifications",
    "restricted": True,
}


def seed(broker, project):
    # Create the project first. A duplicate slug aborts before any other writes.
    broker.call("POST", "/workspace/projects", {"slug": project, "name": DEMO_NAME})
    scope = workspace_path(project, DEMO_ENVIRONMENT)
    fixtures = [
        ("payments", CREDENTIALS["status"], "Dummy payments API"),
        ("notifications", CREDENTIALS["notifications"], "Dummy notifications API"),
        ("catalogue", CREDENTIALS["catalog"], "Dummy catalogue API"),
    ]
    broker.call("POST", scope + "/credential-batches", {
        "entries": [
            {"alias": alias, "value": value, "description": description, "expected_version": 0}
            for alias, value, description in fixtures
        ],
    })
    for role in ("developer", "agent"):
        broker.call("PUT", f"{scope}/members/{role}", {"can_reveal": False})
    broker.call("POST", scope + "/applications", NOTIFICATIONS)
    broker.call("PUT", scope + "/applications/merchant-notifications/access/developer", {"enabled": True})
    return {
        "project": project,
        "environment": DEMO_ENVIRONMENT,
        "workspace": broker.url + "/workspace-ui",
        "applications": ["payments", NOTIFICATIONS["slug"]],
        "agent_operation": "request_catalogue_check",
    }


def write_manifest(path, project):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(
            '[briefkey]\n'
            f'project = "{project}"\n'
            f'environment = "{DEMO_ENVIRONMENT}"\n'
            f'application = "{NOTIFICATIONS["slug"]}"\n'
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=DEMO_PROJECT, help="A new project slug")
    parser.add_argument("--manifest", type=Path, help="Write a new value-free notifications manifest")
    args = parser.parse_args()
    try:
        project = slug(args.project)
        if args.manifest and (args.manifest.exists() or not args.manifest.parent.is_dir()):
            raise OSError("Choose a new manifest path in an existing directory")
        demo_key = os.getenv("BRIEFKEY_DEMO_UPSTREAM_KEY", "fake-payments-key")
        if not demo_key.startswith("fake-"):
            raise ValueError("The seeder requires a synthetic payments value prefixed with fake-")
        token = getpass.getpass("Briefkey owner token: ").strip()
        report = seed(Broker(token), project)
        if args.manifest:
            write_manifest(args.manifest, project)
            report["manifest"] = str(args.manifest)
    except (BrokerError, ValueError, OSError, EOFError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
