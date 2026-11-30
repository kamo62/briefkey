import json
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright

from conftest import AGENT, DEVELOPER, OWNER
from test_workspace import BASE, CATALOGUE, SCOPE, create_checkout, expect_api


def test_audit_filters_and_export_are_scoped_and_keep_values_private(demo):
    activity = SCOPE + "/activity"
    export = activity + "/export"
    marker = "fake-audit-marker-never-export"
    with demo.broker():
        create_checkout(demo, reveal=True)
        expect_api(demo, 204, BASE + "/environments/staging", method="PUT")
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": marker, "expected_version": 0})
        expect_api(demo, 200, CATALOGUE + "/reveal", DEVELOPER, "POST")
        request = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST")
        request_id = request["id"]
        expect_api(demo, 200, SCOPE + "/requests/" + request_id, method="PUT", body={"state": "denied"})
        expect_api(demo, 403, export, DEVELOPER)
        expect_api(demo, 403, export, AGENT)
        expect_api(demo, 422, activity + "?from_time=2&until_time=1")
        expect_api(demo, 422, activity + "?request_id=invalid")
        assert expect_api(demo, 200, activity + "?" + urlencode({"actor": "owner' OR 1=1"})) == []

        revealed = expect_api(
            demo, 200, activity + "?" + urlencode({
                "actor": "developer", "action": "credential revealed", "subject": "catalogue",
            }),
        )
        assert len(revealed) == 1 and revealed[0]["version"] == 1
        assert marker not in json.dumps(revealed)

        selected = activity + "?request_id=" + request_id
        first, = expect_api(demo, 200, selected + "&limit=1")
        second, = expect_api(demo, 200, selected + "&before=" + str(first["id"]))
        assert [first["action"], second["action"]] == ["denied", "approval requested"]
        status, contents = demo.api(export + "?request_id=" + request_id, OWNER)
        assert status == 200
        assert [json.loads(line) for line in contents.splitlines()] == [first, second]
        assert marker.encode() not in contents

        status, staging = demo.api(export.replace("/dev/", "/staging/"), OWNER)
        assert status == 200
        assert all(json.loads(line)["environment"] == "staging" for line in staging.splitlines())
        assert request_id.encode() not in staging


def test_owner_downloads_filtered_activity_in_chromium(demo):
    with demo.broker(), sync_playwright() as playwright:
        create_checkout(demo, reveal=True)
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(demo.url + "/workspace-ui")
            page.get_by_label("Demo account token").fill(OWNER)
            page.get_by_role("button", name="Sign in").click()
            events = page.locator("#events")
            expect(events).to_contain_text("project created")
            page.get_by_label("Action", exact=True).fill("membership updated")
            page.get_by_role("button", name="Filter activity").click()
            expect(events).not_to_contain_text("project created")
            expect(events).to_contain_text("membership updated")
            with page.expect_download() as downloaded:
                page.get_by_role("button", name="Download activity").click()
            artifact = downloaded.value
            assert artifact.suggested_filename == "briefkey-checkout-dev-activity.ndjson"
            records = [json.loads(line) for line in artifact.path().read_text().splitlines()]
            assert len(records) == 2 and {row["action"] for row in records} == {"membership updated"}
            page.get_by_role("button", name="Clear filters").click()
            expect(events).to_contain_text("project created")
        finally:
            browser.close()
