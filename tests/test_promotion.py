import concurrent.futures

from playwright.sync_api import expect, sync_playwright

from conftest import DEVELOPER, OWNER
from test_workspace import BASE, CATALOGUE, SCOPE, create_checkout, expect_api, sign_in_workspace

STAGING = BASE + "/environments/staging"
TARGET = STAGING + "/credentials/checkout-catalogue"
PROMOTE = CATALOGUE + "/promote"


def promote_body(**destination):
    return {
        "source_version": 1,
        "destination": {"environment": "staging", "alias": "checkout-catalogue", "expected_version": 0, **destination},
    }


def setup_promotion(demo):
    create_checkout(demo, reveal=True)
    expect_api(demo, 204, STAGING, method="PUT")
    expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": "fake-promotion-value", "expected_version": 0})


def test_promotion_is_atomic_scoped_and_logged_in_both_environments(demo):
    with demo.broker():
        setup_promotion(demo)
        expect_api(demo, 403, PROMOTE, DEVELOPER, "POST", promote_body())
        expect_api(demo, 422, PROMOTE, method="POST", body=promote_body(environment="dev"))
        expect_api(demo, 404, PROMOTE, method="POST", body=promote_body(environment="missing"))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(lambda _: demo.api(PROMOTE, OWNER, "POST", promote_body())[0], range(2)))
        assert sorted(attempts) == [201, 409]
        expect_api(demo, 404, TARGET + "/reveal", DEVELOPER, "POST")
        assert expect_api(demo, 200, TARGET + "/reveal", method="POST") == {
            "version": 1, "value": "fake-promotion-value",
        }
        row, = expect_api(demo, 200, TARGET + "/versions")
        assert row["promoted_from"] == {"environment": "dev", "alias": "catalogue", "version": 1}
        out, = expect_api(demo, 200, SCOPE + "/activity?subject=catalogue&action=credential%20promoted%20out")
        into, = expect_api(demo, 200, STAGING + "/activity?request_id=" + out["request_id"])
        assert into["action"] == "credential promoted in" and into["subject"] == "checkout-catalogue"
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": "fake-promotion-rotated", "expected_version": 1})
        expect_api(demo, 409, PROMOTE, method="POST", body=promote_body(expected_version=1))


def test_owner_can_promote_version_from_workspace(demo):
    with demo.broker(), sync_playwright() as playwright:
        setup_promotion(demo)
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            sign_in_workspace(page, demo.url, OWNER)
            page.get_by_role("button", name="Promote", exact=True).click()
            page.get_by_label("Destination environment").select_option("staging")
            page.get_by_label("Destination alias").fill("checkout-catalogue")
            page.get_by_role("button", name="Promote version").click()
            expect(page.get_by_role("status")).to_contain_text("Promoted to staging/checkout-catalogue v1")
            page.locator("#environment").select_option("staging")
            page.get_by_role("button", name="Version history", exact=True).click()
            expect(page.locator("#versions")).to_contain_text("promoted from dev/catalogue v1")
        finally:
            browser.close()
