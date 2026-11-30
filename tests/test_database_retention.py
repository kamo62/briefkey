import json
import subprocess
import sys
import time

from conftest import AGENT, OWNER, ROOT
from test_app_sessions import issue_session, store_payments
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def retention(demo, *args):
    return subprocess.run(
        [sys.executable, "database_retention.py", *args], cwd=ROOT, env=demo.env,
        text=True, capture_output=True, timeout=15,
    )


def test_retention_removes_stale_transients_without_erasing_audit(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": "fake-catalog-key", "expected_version": 0})
        expired = issue_session(demo)
        active = issue_session(demo)
        legacy = demo.issue(OWNER)
        invite = expect_api(demo, 201, SCOPE + "/invites", method="POST", body={"display_name": "Synthetic"})
        pending = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST")
        in_flight = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST")
        events = expect_api(demo, 200, SCOPE + "/activity")
        old = int(time.time()) - 8 * 86400
        with demo.connect() as connection:
            connection.execute("UPDATE grants SET expires_at = ?", (old,))
            connection.execute("UPDATE app_sessions SET expires_at = ? WHERE id = ?", (old, expired["id"]))
            connection.execute("UPDATE workspace_invites SET expires_at = ? WHERE id = ?", (old, invite["id"]))
            connection.execute("UPDATE agent_requests SET expires_at = ?", (old,))
            connection.execute(
                "UPDATE agent_requests SET state = 'executing', started_at = ? WHERE id = ?",
                (old, in_flight["id"]),
            )
        invalid = retention(demo, "--days", "1", "--apply")
        assert invalid.returncode == 1 and "retention period" in invalid.stderr
        checked = retention(demo, "--days", "7")
        assert checked.returncode == 0, checked.stderr
        expected = {"grants": 1, "app_sessions": 1, "workspace_invites": 1, "agent_requests": 1}
        assert json.loads(checked.stdout)["rows"] == expected
        assert legacy not in checked.stdout and active["token"] not in checked.stdout
        path = SCOPE + "/requests/" + pending["id"]
        assert expect_api(demo, 200, path, AGENT)["state"] == "expired"

        applied = retention(demo, "--days", "7", "--apply")
        assert applied.returncode == 0, applied.stderr
        assert json.loads(applied.stdout)["rows"] == expected
        assert all(value == 0 for value in json.loads(retention(demo, "--days", "7").stdout)["rows"].values())
        expect_api(demo, 404, path, AGENT)
        assert expect_api(demo, 200, SCOPE + "/requests/" + in_flight["id"], AGENT)["state"] == "executing"
        assert expect_api(demo, 200, SCOPE + "/activity") == events
        expect_api(demo, 200, SCOPE + "/payments/status", active["token"])
