import json
import subprocess
import sys

from conftest import DEVELOPER, OWNER, ROOT, Demo
from test_account_access import DIRECTORY, new_developer
from test_app_sessions import issue_session, store_payments
from test_applications import APP, CREDENTIAL, REGISTER, REGISTRATIONS
from test_database_backup import backup
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def inventory(demo, path):
    return subprocess.run(
        [sys.executable, "recovery_access.py", "--output", str(path)],
        cwd=ROOT, env=demo.env, text=True, capture_output=True, timeout=15,
    )


def restore_with_inventory(target, archive, permissions):
    return subprocess.run(
        [sys.executable, "database_backup.py", "restore", str(archive), "--access-inventory", str(permissions)],
        cwd=ROOT, env=target.env, text=True, capture_output=True, timeout=15,
    )


def test_recovery_does_not_restore_pre_offboarding_access(demo_factory, tmp_path):
    source = Demo(tmp_path / "snapshot-source.db")
    source.migrate()
    target = demo_factory("restored.db")
    target.migrate()
    target.env["BRIEFKEY_VAULT_KEY"] = source.env["BRIEFKEY_VAULT_KEY"]
    archive = tmp_path / "older-backup.bk"
    permissions = tmp_path / "access.json"

    with source.broker():
        create_checkout(source, reveal=True)
        store_payments(source)
        account = new_developer(source, "Departing developer")
        token = account["token"]
        issued = issue_session(source, token)
        expect_api(source, 200, CATALOGUE, method="PUT", body={"value": "fake-catalogue", "expected_version": 0})
        expect_api(source, 200, CREDENTIAL, method="PUT", body={"value": "fake-notifications-key", "expected_version": 0})
        expect_api(source, 201, REGISTRATIONS, method="POST", body={**REGISTER, "restricted": True})
        expect_api(source, 204, APP + "/access/developer", method="PUT", body={"enabled": True})
        legacy = source.issue(OWNER)
        assert backup(source, "create", archive).returncode == 0

        expect_api(source, 204, DIRECTORY + "/" + account["actor"], method="DELETE")
        expect_api(source, 204, APP + "/access/developer", method="PUT", body={"enabled": False})
        expect_api(source, 204, SCOPE + "/members/developer", method="PUT", body={"can_reveal": False})
        result = inventory(source, permissions)
        assert result.returncode == 0, result.stderr
        assert inventory(source, permissions).returncode != 0

    inventory_data = json.loads(permissions.read_text())
    assert inventory_data["accounts"] == []
    assert inventory_data["applications"] == []
    assert token not in str(inventory_data) and "fake-catalogue" not in str(inventory_data)
    invalid = tmp_path / "invalid-access.json"
    invalid.write_text(json.dumps({**inventory_data, "memberships": [{}]}))
    rejected = restore_with_inventory(target, archive, invalid)
    assert rejected.returncode != 0 and "invalid entries" in rejected.stderr
    assert "ValidationError" not in rejected.stderr

    result = restore_with_inventory(target, archive, permissions)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["access_reconciliation"] == {
        "accounts_disabled": 1, "memberships_removed": 1, "reveal_removed": 1, "application_access_removed": 1,
    }
    with target.broker():
        expect_api(target, 401, "/workspace/identity", token)
        expect_api(target, 401, SCOPE + "/payments/status", issued["token"])
        expect_api(target, 401, "/sandbox/catalog", legacy, "POST")
        expect_api(target, 403, CATALOGUE + "/reveal", DEVELOPER, "POST")
        expect_api(target, 404, APP + "/sessions", DEVELOPER, "POST")
        assert expect_api(target, 200, CATALOGUE + "/reveal", OWNER, "POST")["value"] == "fake-catalogue"
        actions = [event["action"] for event in expect_api(target, 200, SCOPE + "/activity")]
        assert set(actions[:3]) == {"credential revealed", "restore reveal removed", "restore membership removed"}
