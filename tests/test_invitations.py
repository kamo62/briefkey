import concurrent.futures
import json

from playwright.sync_api import expect, sync_playwright

from conftest import AGENT, DEVELOPER, OWNER
from test_workspace import BASE, SCOPE, create_checkout, expect_api, sign_in_workspace


def invite(demo, display_name="Demo joiner", *, reveal=False):
    return expect_api(demo, 201, SCOPE + "/invites", method="POST", body={
        "display_name": display_name, "can_reveal": reveal,
    })


def accept(demo, token, status=201):
    return expect_api(demo, status, "/workspace/invite-acceptance", "", "POST", {"token": token})


def test_invites_are_single_use_revocable_and_scoped(demo):
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 204, BASE + "/environments/staging", method="PUT")
        expect_api(demo, 403, SCOPE + "/invites", DEVELOPER, "POST", {"display_name": "Unauthorised"})
        expect_api(demo, 403, SCOPE + "/invites", AGENT)
        invited = invite(demo, reveal=True)
        visible = expect_api(demo, 200, SCOPE + "/invites")
        assert visible == [{
            "id": invited["id"], "display_name": "Demo joiner",
            "can_reveal": 1, "expires_at": invited["expires_at"],
        }]

        def claim(_):
            return demo.api("/workspace/invite-acceptance", "", "POST", {"token": invited["token"]})

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(claim, range(2)))
        assert sorted(status for status, _ in attempts) == [201, 401]
        account = next(json.loads(body) for status, body in attempts if status == 201)
        token = account["token"]
        assert expect_api(demo, 200, "/workspace/identity", token) == {
            "actor": account["actor"], "display_name": "Demo joiner",
        }
        assert expect_api(demo, 200, BASE + "/environments", token) == [{"slug": "dev", "can_reveal": 1}]
        expect_api(demo, 404, BASE + "/environments/staging/credentials", token)

        revoked = invite(demo, "Revoked joiner")
        expect_api(demo, 204, SCOPE + "/invites/" + revoked["id"], method="DELETE")
        accept(demo, revoked["token"], 401)
        expired = invite(demo, "Expired joiner")
        with demo.connect() as db:
            db.execute("UPDATE workspace_invites SET expires_at = 0 WHERE id = ?", (expired["id"],))
        accept(demo, expired["token"], 401)
        assert not expect_api(demo, 200, SCOPE + "/invites")

        events = expect_api(demo, 200, SCOPE + "/activity")
        invitation_events = [row for row in events if row["request_id"] == invited["id"]]
        assert [row["action"] for row in invitation_events] == ["invitation accepted", "invitation issued"]
        assert invitation_events[0]["actor"] == account["actor"]
        assert invited["token"] not in json.dumps(events) and token not in json.dumps(events)
        with demo.connect() as db:
            accounts = db.execute("SELECT token_digest FROM local_accounts").fetchall()
        assert len(accounts) == 1 and token != accounts[0]["token_digest"]


def test_joiner_accepts_browser_invitation_and_loses_access_on_removal(demo):
    with demo.broker(), sync_playwright() as playwright:
        create_checkout(demo)
        expect_api(demo, 200, SCOPE + "/credentials/demo-token", method="PUT", body={
            "value": "fake-browser-reveal-marker", "expected_version": 0,
        })
        browser = playwright.chromium.launch()
        try:
            owner = browser.new_context().new_page()
            sign_in_workspace(owner, demo.url, OWNER)
            owner.get_by_label("Developer name").fill("Browser joiner")
            owner.get_by_label("Allow invited developer to reveal values").check()
            owner.get_by_role("button", name="Issue invitation").click()
            expect(owner.get_by_role("status")).to_have_text("Invitation issued.")
            invitation = owner.get_by_label("Issued invitation token").input_value()

            joiner = browser.new_context().new_page()
            joiner.goto(demo.url + "/workspace-ui")
            joiner.get_by_label("Invitation token", exact=True).fill(invitation)
            joiner.get_by_role("button", name="Accept invitation").click()
            expect(joiner.get_by_role("status")).to_have_text("Invitation accepted.")
            account = joiner.get_by_label("Issued account token").input_value()
            assert account.startswith("bk_dev_")
            joiner.get_by_role("button", name="Hide account token").click()
            expect(joiner.get_by_label("Issued account token")).to_be_hidden()
            joiner.get_by_role("button", name="Reveal value").click()
            expect(joiner.get_by_label("Revealed credential")).to_have_value("fake-browser-reveal-marker")
            expect(joiner.get_by_role("status")).not_to_contain_text("fake-browser-reveal-marker")

            owner.get_by_role("button", name="Refresh workspace").click()
            owner.get_by_role("button", name="Remove Browser joiner").click()
            expect(owner.get_by_role("status")).to_have_text("Membership removed.")
            joiner.get_by_role("button", name="Refresh workspace").click()
            expect(joiner.get_by_role("status")).to_contain_text("No project access")
            expect(joiner.get_by_label("Revealed credential")).to_be_hidden()
            expect_api(demo, 404, SCOPE + "/credentials/demo-token/reveal", account, "POST")
        finally:
            browser.close()
