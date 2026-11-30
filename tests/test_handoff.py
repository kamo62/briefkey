import concurrent.futures
import hashlib
import json
import re
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

from conftest import OWNER, DEVELOPER, ROOT


def test_api_enforces_membership_scope_expiry_and_single_use(demo):
    with demo.broker():
        assert demo.api("/grants?scope=catalog", DEVELOPER, "POST")[0] == 403
        assert demo.api("/project/developer", DEVELOPER, "PUT")[0] == 403
        assert demo.api("/project/developer", OWNER, "PUT")[0] == 200
        assert demo.api("/grants?scope=reveal", DEVELOPER, "POST")[0] == 403
        assert demo.api("/project/activity", DEVELOPER)[0] == 403
        expired = demo.issue()
        with demo.connect() as db:
            db.execute(
                "UPDATE grants SET expires_at = 0 WHERE digest = ?",
                (hashlib.sha256(expired.encode()).hexdigest(),),
            )
        assert demo.api("/sandbox/catalog", expired, "POST")[0] == 401

        grant = demo.issue(scope="status")
        assert demo.api("/sandbox/catalog", grant, "POST")[0] == 401
        with concurrent.futures.ThreadPoolExecutor() as pool:
            attempts = list(pool.map(lambda _: demo.api("/sandbox/status", grant, "POST"), range(2)))
        assert sorted(status for status, _ in attempts) == [200, 401]
        assert all(b"fake-test-upstream-marker" not in body for _, body in attempts)
        status, audit = demo.api("/project/activity", OWNER)
        assert status == 200
        assert b"fake-test-upstream-marker" not in audit and grant.encode() not in audit

        status, body = demo.api("/grants?scope=reveal", OWNER, "POST")
        assert status == 201
        reveal = json.loads(body)
        revoke_path = "/project/grants/" + reveal["grant_id"]
        assert demo.api(revoke_path, DEVELOPER, "DELETE")[0] == 403
        assert demo.api(revoke_path, OWNER, "DELETE")[0] == 204
        assert demo.api(revoke_path, OWNER, "DELETE")[0] == 404
        assert demo.api("/sandbox/reveal", reveal["token"], "POST")[0] == 401
        status, audit = demo.api("/project/activity", OWNER)
        assert status == 200
        events = [event for event in json.loads(audit) if event["grant_id"] == reveal["grant_id"]]
        assert [event["action"] for event in events] == ["grant revoked", "grant issued"]
        assert reveal["token"].encode() not in audit

        outstanding = demo.issue()
        assert demo.api("/project/developer", OWNER, "DELETE")[0] == 200
        assert demo.api("/sandbox/catalog", outstanding, "POST")[0] == 401
        assert demo.api("/project/developer", OWNER, "PUT")[0] == 200
        assert demo.api("/sandbox/catalog", outstanding, "POST")[0] == 401


def test_owner_and_developer_handoff_in_chromium(demo):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        owner = browser.new_context().new_page()
        developer = browser.new_context().new_page()
        with demo.broker():
            sign_in(owner, OWNER, demo.url)
            owner.get_by_role("button", name="Add developer").click()
            expect(owner.get_by_text("access granted", exact=False)).to_be_visible()
            sign_in(developer, DEVELOPER, demo.url)
            expect(developer.get_by_role("heading", name="Checkout · Development")).to_be_visible()

            developer.get_by_label("Action").select_option("catalog")
            developer.get_by_role("button", name="Issue a five-minute grant").click()
            expect(developer.get_by_role("status")).to_contain_text("Grant issued")
            grant = developer.get_by_label("Single-use grant").input_value()
            run = subprocess.run(
                [sys.executable, "demo_client.py", "catalog"], cwd=ROOT,
                input=grant + "\n", env=demo.env, text=True, capture_output=True, check=True, timeout=10,
            )
            assert run.stdout.strip() == "catalog: ok"
            developer.get_by_role("button", name="Issue a five-minute grant").click()
            expect(developer.get_by_label("Single-use grant")).not_to_have_value(grant)
            expect(developer.get_by_label("Single-use grant")).to_have_value(
                re.compile(r"^bk_")
            )
            unredeemed = developer.get_by_label("Single-use grant").input_value()

        with demo.broker():
            sign_in(owner, OWNER, demo.url)
            expect(owner.get_by_text("developer · credential used · catalog · demo-v1", exact=False)).to_be_visible()
            expect(owner.get_by_text("owner · access granted · developer", exact=False)).to_be_visible()
            owner.get_by_role("button", name="Remove developer").click()
            expect(owner.get_by_text("access removed", exact=False)).to_be_visible()
            developer.get_by_role("button", name="Issue a five-minute grant").click()
            expect(developer.get_by_role("status")).to_have_text("Project membership required")
            assert demo.api("/sandbox/catalog", unredeemed, "POST")[0] == 401
        browser.close()


def sign_in(page, token, url):
    page.goto(url)
    page.get_by_label("Demo account token").fill(token)
    page.get_by_role("button", name="Sign in").click()
