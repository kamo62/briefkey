import json
import os
import subprocess
import sys

from conftest import AGENT, DEVELOPER, OWNER, ROOT, Demo
from test_app_sessions import issue_session, store_payments
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def backup(demo, mode, path, *, key=None):
    env = dict(demo.env)
    if key is not None:
        env["BRIEFKEY_VAULT_KEY"] = key
    return subprocess.run(
        [sys.executable, "database_backup.py", mode, str(path)],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=15,
    )


def test_encrypted_backup_restores_across_backends_without_live_grants(demo_factory, tmp_path):
    target = demo_factory("restored.db")
    source = Demo(tmp_path / "original.db")
    source.migrate()
    target.migrate()
    marker = "fake-backup-sensitive-value"
    with source.broker():
        create_checkout(source, reveal=True)
        expect_api(source, 200, CATALOGUE, method="PUT", body={"value": marker, "expected_version": 0})
        store_payments(source)
        session = issue_session(source)
        request = expect_api(source, 201, SCOPE + "/requests", AGENT, "POST", {"item": "sku-demo"})
        events = expect_api(source, 200, SCOPE + "/activity")

    encrypted = tmp_path / "snapshot.bk"
    result = backup(source, "create", encrypted)
    assert result.returncode == 0, result.stderr
    assert marker.encode() not in encrypted.read_bytes()
    if os.name != "nt":
        assert encrypted.stat().st_mode & 0o077 == 0
    assert "already exists" in backup(source, "create", encrypted).stderr
    inspected = backup(source, "inspect", encrypted)
    assert inspected.returncode == 0, inspected.stderr
    assert json.loads(inspected.stdout)["tables"]["credential_versions"] == 2
    assert marker not in inspected.stdout and session["token"] not in inspected.stdout

    wrong_key = backup(target, "restore", encrypted)
    assert wrong_key.returncode == 1 and "integrity check failed" in wrong_key.stderr
    tampered = tmp_path / "tampered.bk"
    original = encrypted.read_bytes()
    tampered.write_bytes(original[:30] + (b"B" if original[30:31] == b"A" else b"A") + original[31:])
    target.env["BRIEFKEY_VAULT_KEY"] = source.env["BRIEFKEY_VAULT_KEY"]
    modified = backup(target, "restore", tampered)
    assert modified.returncode == 1 and "integrity check failed" in modified.stderr

    result = backup(target, "restore", encrypted)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["tables"]["app_sessions"] == {"rows": 1, "revoked": 1}
    assert "Target must be empty" in backup(target, "restore", encrypted).stderr
    with target.broker():
        assert expect_api(target, 200, SCOPE + "/activity") == events
        assert expect_api(target, 200, SCOPE + "/requests/" + request["id"], AGENT)["state"] == "revoked"
        expect_api(target, 401, SCOPE + "/payments/status", session["token"])
        assert expect_api(target, 200, CATALOGUE + "/reveal", DEVELOPER, "POST")["value"] == marker
        assert expect_api(target, 200, SCOPE + "/activity", OWNER)[0]["id"] == events[0]["id"] + 1


def test_backup_reads_a_postgresql_snapshot(demo_factory, tmp_path):
    source = demo_factory("source.db")
    source.migrate()
    with source.broker():
        create_checkout(source)
        store_payments(source)
    archive = tmp_path / "archive.bk"
    result = backup(source, "create", archive)
    assert result.returncode == 0, result.stderr
    result = backup(source, "inspect", archive)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["tables"]["credential_versions"] == 1
