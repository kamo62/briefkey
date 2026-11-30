"""Run a development process with project-scoped access."""

import argparse
import getpass
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from application_contracts import ADAPTERS
from client_api import Broker, BrokerError, slug, workspace_path
from project_manifest import read_manifest


@contextmanager
def application_access(broker, sessions_path):
    session = broker.call("POST", sessions_path)
    try:
        yield session["token"]
    finally:
        try:
            broker.call("DELETE", f"{sessions_path}/{session['id']}")
        except BrokerError:
            print("Could not close the application session. It will expire automatically.", file=sys.stderr)


def run_application(broker, path, application, command, child_env):
    available = broker.call("GET", path + "/applications")
    registration = next((row for row in available if row["slug"] == application and row["available"]), None)
    if registration is None:
        raise BrokerError("Application is unavailable. Check the selected environment and your project access.")
    adapter = ADAPTERS.get(registration["adapter"])
    if adapter is None:
        raise BrokerError("This launcher does not support the application's HTTP contract")
    app_path = f"{path}/applications/{application}"
    with application_access(broker, app_path + "/sessions") as grant:
        child_env[adapter.url_variable] = broker.url + app_path
        child_env[adapter.key_variable] = grant
        return subprocess.run(command, env=child_env, check=False).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project")
    parser.add_argument("--environment")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--credential")
    modes.add_argument("--payments", action="store_true")
    modes.add_argument("--application")
    modes.add_argument("--manifest", type=Path)
    parser.add_argument("--variable")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("Specify a command after --.")
    if args.credential and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", args.variable or ""):
        parser.error("Raw reveal requires an uppercase destination variable.")
    if not args.credential and args.variable:
        parser.error("Use --variable with an explicit credential reveal.")
    if args.manifest and (args.project or args.environment):
        parser.error("Choose the project and environment in the manifest.")
    if not args.manifest and not args.project:
        parser.error("Specify a project or a manifest.")

    try:
        selection = read_manifest(args.manifest) if args.manifest else None
        project = selection.project if selection else args.project
        environment = selection.environment if selection else args.environment or "dev"
        application = selection.application if selection else args.application
        path = workspace_path(project, environment)
        if application:
            application = slug(application)
        token = getpass.getpass("Briefkey developer token: ").strip()
        broker = Broker(token)
        child_env = {
            key: value for key, value in os.environ.items() if not key.startswith("BRIEFKEY_")
        }
        if application:
            return run_application(broker, path, application, command, child_env)
        if args.payments:
            with application_access(broker, path + "/app-sessions") as grant:
                child_env["PAYMENTS_API_URL"] = broker.url + path + "/payments"
                child_env["PAYMENTS_API_KEY"] = grant
                return subprocess.run(command, env=child_env, check=False).returncode
        alias = slug(args.credential)
        value = broker.call("POST", f"{path}/credentials/{alias}/reveal")["value"]
        child_env[args.variable] = value
        return subprocess.run(command, env=child_env, check=False).returncode
    except (ValueError, BrokerError, OSError, EOFError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
