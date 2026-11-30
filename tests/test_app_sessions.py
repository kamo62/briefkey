import json
import subprocess
import sys

from conftest import AGENT, DEVELOPER, ROOT, UPSTREAM_KEY
from test_workspace import BASE, SCOPE, create_checkout, expect_api


def store_payments(demo, value=UPSTREAM_KEY, version=0):
    return expect_api(demo, 200, SCOPE + "/credentials/payments", method="PUT", body={
        "value": value, "expected_version": version,
    })


def issue_session(demo, token=DEVELOPER):
    return expect_api(demo, 201, SCOPE + "/app-sessions", token, "POST")


def test_repeat_use_rotation_and_revocation(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo, "fake-wrong-payments-key")
        session = issue_session(demo)
        token = session["token"]
        target = SCOPE + "/payments/status"
        expect_api(demo, 502, target, token)
        store_payments(demo, version=1)
        assert expect_api(demo, 200, target, token) == {"status": "ok"}
        assert expect_api(demo, 200, target, token) == {"status": "ok"}
        expect_api(demo, 401, BASE + "/environments/staging/payments/status", token)
        expect_api(demo, 403, SCOPE + "/app-sessions", AGENT, "POST")
        expect_api(demo, 401, SCOPE + "/requests", token, "POST")

        active = expect_api(demo, 200, SCOPE + "/app-sessions")
        assert active == [{
            "actor": "developer", "id": session["id"], "expires_at": session["expires_at"],
        }]
        expect_api(demo, 204, SCOPE + "/app-sessions/" + session["id"], method="DELETE")
        expect_api(demo, 401, target, token)
        assert not expect_api(demo, 200, SCOPE + "/app-sessions")

        audit = expect_api(demo, 200, SCOPE + "/activity")
        events = [row for row in audit if row["request_id"] == session["id"]]
        assert [row["action"] for row in events] == [
            "app session revoked", "app call succeeded", "app call started", "app call succeeded",
            "app call started", "app call failed", "app call started", "app session issued",
        ]
        assert [row["version"] for row in events if row["version"]] == [2, 2, 2, 2, 1, 1]
        assert token not in json.dumps(audit) and UPSTREAM_KEY not in json.dumps(audit)


def test_membership_and_expiry_end_sessions(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        target = SCOPE + "/payments/status"
        expired = issue_session(demo)
        with demo.connect() as db:
            db.execute("UPDATE app_sessions SET expires_at = 0 WHERE id = ?", (expired["id"],))
        expect_api(demo, 401, target, expired["token"])
        active = issue_session(demo)
        expect_api(demo, 204, SCOPE + "/members/developer", method="DELETE")
        expect_api(demo, 404, SCOPE + "/app-sessions", DEVELOPER, "POST")
        expect_api(demo, 204, SCOPE + "/members/developer", method="PUT", body={})
        expect_api(demo, 401, target, active["token"])


def test_same_application_uses_broker_or_native_upstream(demo):
    command = [sys.executable, "sample_application.py"]
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        brokered = subprocess.run(
            [sys.executable, "briefkey.py", "--project", "checkout", "--payments", "--", *command],
            cwd=ROOT, env=demo.env, input=DEVELOPER + "\n", text=True, capture_output=True,
            timeout=10, check=True,
        )
        assert brokered.stdout.splitlines() == ["payments: ok", "payments: ok"]
        assert not expect_api(demo, 200, SCOPE + "/app-sessions")
    native_env = dict(demo.env, PAYMENTS_API_URL=f"http://127.0.0.1:{demo.upstream_port}", PAYMENTS_API_KEY=UPSTREAM_KEY)
    native = subprocess.run(command, cwd=ROOT, env=native_env, text=True, capture_output=True, timeout=10, check=True)
    assert native.stdout == brokered.stdout
