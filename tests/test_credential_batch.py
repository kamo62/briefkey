import json

from playwright.sync_api import expect, sync_playwright

from conftest import DEVELOPER, OWNER
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api, sign_in_workspace

BATCH = SCOPE + "/credential-batches"


def entries(marker):
    return {
        "entries": [
            {"alias": "catalogue", "value": marker + "-catalogue", "expected_version": 0},
            {"alias": "payments", "value": marker + "-payments", "expected_version": 0},
        ],
    }


def test_batch_preview_and_commit_are_atomic_and_redacted(demo):
    marker = "fake-batch-value"
    batch = entries(marker)
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 403, BATCH + "/preview", DEVELOPER, "POST", batch)
        preview = expect_api(demo, 200, BATCH + "/preview", method="POST", body=batch)
        assert preview["changes"] == [
            {"alias": "catalogue", "current_version": 0, "next_version": 1},
            {"alias": "payments", "current_version": 0, "next_version": 1},
        ]
        assert marker not in json.dumps(preview)
        assert expect_api(demo, 200, SCOPE + "/credentials") == []
        expect_api(demo, 200, CATALOGUE, method="PUT", body={
            "value": "fake-concurrent-change", "expected_version": 0,
        })
        status, response = demo.api(BATCH, OWNER, "POST", batch)
        assert status == 409 and b"catalogue" in response and marker.encode() not in response
        assert [row["alias"] for row in expect_api(demo, 200, SCOPE + "/credentials")] == ["catalogue"]
        batch["entries"][0]["expected_version"] = 1
        result = expect_api(demo, 201, BATCH, method="POST", body=batch)
        assert [change["next_version"] for change in result["changes"]] == [2, 1]
        audit = expect_api(demo, 200, SCOPE + "/activity?request_id=" + result["id"])
        assert {row["subject"] for row in audit} == {"catalogue", "payments"}
        assert len(audit) == 2 and marker not in json.dumps(audit)

        malformed = {"entries": [batch["entries"][0]] * 2}
        status, response = demo.api(BATCH, OWNER, "POST", malformed)
        assert status == 422 and marker.encode() not in response


def test_owner_reviews_batch_metadata_before_storing_in_chromium(demo):
    with demo.broker(), sync_playwright() as playwright:
        create_checkout(demo)
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            sign_in_workspace(page, demo.url, OWNER)
            page.get_by_text("Store several credential versions").click()
            data = page.get_by_label("Credential entries (JSON array)")
            batch = json.dumps(entries("fake-browser-batch")["entries"])
            store_button = page.get_by_role("button", name="Store batch")
            assert store_button.is_disabled()
            data.fill(batch)
            page.get_by_role("button", name="Preview batch").click()
            preview = page.locator("#batch-preview")
            expect(preview).to_contain_text("catalogue")
            expect(preview).not_to_contain_text("fake-browser-batch")
            data.fill(batch + " ")
            assert store_button.is_disabled()
            page.get_by_role("button", name="Preview batch").click()
            store_button.click()
            expect(page.get_by_role("status")).to_have_text("Stored 2 credential versions.")
            assert not data.input_value()
            expect(page.locator("#credentials")).to_contain_text("payments · v1")
        finally:
            browser.close()
