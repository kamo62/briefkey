import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

from conftest import DEVELOPER, OWNER, ROOT
from test_app_sessions import issue_session, store_payments
from test_workspace import BASE, SCOPE, create_checkout, expect_api

REGISTRATIONS = SCOPE + "/applications"
APP = REGISTRATIONS + "/merchant-notifications"
CREDENTIAL = SCOPE + "/credentials/notifications"
REGISTER = {
    "slug": "merchant-notifications", "name": "Merchant notifications",
    "adapter": "notifications", "alias": "notifications",
}


def test_registered_sessions_guard_application_scope_and_lifecycle(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        expect_api(demo, 403, REGISTRATIONS, DEVELOPER, "POST", REGISTER)
        expect_api(demo, 409, REGISTRATIONS, method="POST", body=REGISTER)
        expect_api(demo, 200, CREDENTIAL, method="PUT", body={"value": "fake-notifications-key", "expected_version": 0})
        expect_api(demo, 201, REGISTRATIONS, method="POST", body=REGISTER)
        expect_api(demo, 409, REGISTRATIONS, method="POST", body=REGISTER)
        session = expect_api(demo, 201, APP + "/sessions", DEVELOPER, "POST")
        payments = issue_session(demo)
        expect_api(demo, 200, APP + "/status", session["token"])
        expect_api(demo, 401, APP + "/status", payments["token"])
        expect_api(demo, 401, SCOPE + "/payments/status", session["token"])
        expect_api(demo, 401, APP.replace("/dev/", "/staging/") + "/status", session["token"])
        expect_api(demo, 404, SCOPE + "/app-sessions/" + session["id"], method="DELETE")
        expect_api(demo, 204, APP + "/state", method="PUT", body={"disabled": True})
        expect_api(demo, 409, APP + "/sessions", DEVELOPER, "POST")
        expect_api(demo, 204, APP + "/state", method="PUT", body={"disabled": False})
        expect_api(demo, 401, APP + "/status", session["token"])
        fresh = expect_api(demo, 201, APP + "/sessions", DEVELOPER, "POST")
        expect_api(demo, 204, CREDENTIAL + "/state", method="PUT", body={"retired": True})
        expect_api(demo, 401, APP + "/status", fresh["token"])
        assert [row["slug"] for row in expect_api(demo, 200, REGISTRATIONS, DEVELOPER)] == ["payments"]
        assert not expect_api(demo, 200, APP + "/sessions")
        expect_api(demo, 200, SCOPE + "/payments/status", payments["token"])


def test_owner_registers_second_application_and_developer_runs_manifest(demo, tmp_path):
    command = [sys.executable, str(ROOT / "sample_notifications.py")]
    manifest = tmp_path / "briefkey.toml"
    manifest.write_text(
        '[briefkey]\nproject = "checkout"\nenvironment = "dev"\napplication = "merchant-notifications"\n',
        encoding="utf-8",
    )
    with demo.broker(), sync_playwright() as playwright:
        create_checkout(demo)
        expect_api(demo, 200, CREDENTIAL, method="PUT", body={"value": "fake-notifications-key", "expected_version": 0})
        browser = playwright.chromium.launch()
        owner = browser.new_page()
        owner.goto(demo.url + "/workspace-ui")
        owner.get_by_label("Demo account token").fill(OWNER)
        owner.get_by_role("button", name="Sign in").click()
        owner.get_by_label("Application name").fill(REGISTER["name"])
        owner.get_by_label("Application slug").fill(REGISTER["slug"])
        owner.get_by_label("Sandbox integration").select_option(REGISTER["adapter"])
        owner.get_by_label("Application credential", exact=True).select_option(REGISTER["alias"])
        owner.get_by_role("button", name="Register application").click()
        expect(owner.get_by_role("status")).to_have_text("Application registered.")
        browser.close()

        env = dict(demo.env, NOTIFICATIONS_API_URL="http://127.0.0.1:1", NOTIFICATIONS_API_KEY="fake-shadow-key")
        launch = subprocess.run(
            [sys.executable, str(ROOT / "briefkey.py"), "--manifest", str(manifest), "--", *command],
            cwd=tmp_path, env=env, input=DEVELOPER + "\n", text=True, capture_output=True,
            timeout=10, check=True,
        )
        assert launch.stdout.strip() == "notifications: ok"
        assert not expect_api(demo, 200, APP + "/sessions")
        events = expect_api(demo, 200, SCOPE + "/activity")
        assert [row["action"] for row in events[:4]] == [
            "app session revoked", "app call succeeded", "app call started", "app session issued",
        ]
        expect_api(demo, 204, BASE + "/environments/staging", method="PUT")

    native = subprocess.run(
        command, cwd=tmp_path, timeout=10, text=True, capture_output=True, check=True,
        env=dict(demo.env, NOTIFICATIONS_API_URL=f"http://127.0.0.1:{demo.upstream_port}/notifications",
                 NOTIFICATIONS_API_KEY="fake-notifications-key"),
    )
    assert native.stdout == launch.stdout


def test_restricted_application_requires_explicit_access_and_revokes_sessions(demo):
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 200, CREDENTIAL, method="PUT", body={"value": "fake-notifications-key", "expected_version": 0})
        expect_api(demo, 201, REGISTRATIONS, method="POST", body={**REGISTER, "restricted": True})
        policy = APP + "/access"
        member = policy + "/developer"
        assert expect_api(demo, 200, REGISTRATIONS, DEVELOPER) == []
        expect_api(demo, 404, APP + "/sessions", DEVELOPER, "POST")
        expect_api(demo, 403, member, DEVELOPER, "PUT", {"enabled": True})
        expect_api(demo, 404, policy + "/agent", method="PUT", body={"enabled": True})
        expect_api(demo, 204, member, method="PUT", body={"enabled": True})
        assert expect_api(demo, 200, policy) == [{"actor": "developer", "display_name": "developer", "allowed": True}]
        session = expect_api(demo, 201, APP + "/sessions", DEVELOPER, "POST")
        expect_api(demo, 200, APP + "/status", session["token"])
        expect_api(demo, 204, member, method="PUT", body={"enabled": False})
        expect_api(demo, 401, APP + "/status", session["token"])

        expect_api(demo, 204, member, method="PUT", body={"enabled": True})
        replacement = expect_api(demo, 201, APP + "/sessions", DEVELOPER, "POST")
        expect_api(demo, 204, SCOPE + "/members/developer", method="DELETE")
        expect_api(demo, 204, SCOPE + "/members/developer", method="PUT", body={})
        expect_api(demo, 401, APP + "/status", replacement["token"])
        expect_api(demo, 404, APP + "/sessions", DEVELOPER, "POST")
        assert not expect_api(demo, 200, policy)[0]["allowed"]
