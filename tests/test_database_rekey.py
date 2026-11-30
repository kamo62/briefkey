import json
import subprocess
import sys

from cryptography.fernet import Fernet

from conftest import ROOT
from test_workspace import CATALOGUE, create_checkout, expect_api


def rotate(demo, *options, replacement=None):
    env = dict(demo.env)
    if replacement is not None:
        env["BRIEFKEY_NEW_VAULT_KEY"] = replacement
    return subprocess.run(
        [sys.executable, "database_rekey.py", *options], cwd=ROOT,
        env=env, text=True, capture_output=True, timeout=15,
    )


def seed(demo):
    with demo.broker():
        create_checkout(demo, reveal=True)
        for version in range(2):
            expect_api(demo, 200, CATALOGUE, method="PUT", body={
                "value": f"fake-rotation-{version}", "expected_version": version,
            })


def blobs(demo):
    with demo.connect() as connection:
        return [
            row["ciphertext"] for row in
            connection.execute("SELECT ciphertext FROM credential_versions ORDER BY version")
        ]


def test_vault_rotation_verifies_and_reencrypts_all_versions(demo):
    seed(demo)
    before = blobs(demo)
    old = demo.env["BRIEFKEY_VAULT_KEY"]
    new = Fernet.generate_key().decode()
    checked = rotate(demo)
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout) == {"status": "verified", "versions": 2}
    assert blobs(demo) == before
    attempt = rotate(demo, "--apply", replacement=old)
    assert attempt.returncode != 0
    assert old not in attempt.stderr
    result = rotate(demo, "--apply", replacement=new)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"status": "rotated", "versions": 2}
    assert all(prior != rotated for prior, rotated in zip(before, blobs(demo), strict=True))
    with demo.broker():
        expect_api(demo, 503, CATALOGUE + "/reveal", method="POST")
    demo.env["BRIEFKEY_VAULT_KEY"] = new
    with demo.broker():
        expect_api(demo, 200, CATALOGUE + "/restore", method="POST", body={
            "source_version": 1, "expected_version": 2,
        })
        assert expect_api(demo, 200, CATALOGUE + "/reveal", method="POST") == {
            "version": 3, "value": "fake-rotation-0",
        }


def test_failed_rekey_rolls_back_earlier_versions(demo):
    seed(demo)
    first, _ = blobs(demo)
    changed = b"invalid-test-ciphertext"
    with demo.connect() as connection:
        connection.execute("UPDATE credential_versions SET ciphertext = ? WHERE version = 2", (changed,))
    result = rotate(demo, "--apply", replacement=Fernet.generate_key().decode())
    assert result.returncode != 0 and "No key change committed" in result.stderr
    assert blobs(demo) == [first, changed]
