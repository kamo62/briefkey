import asyncio
import concurrent.futures
import queue
import json
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.sync_api import expect, sync_playwright

from conftest import AGENT, DEVELOPER, OWNER, ROOT

BASE = "/workspace/projects/checkout"
SCOPE = BASE + "/environments/dev"
CATALOGUE = SCOPE + "/credentials/catalogue"


def expect_api(demo, status, path, actor=OWNER, method="GET", body=None):
    actual, payload = demo.api(path, actor, method, body)
    assert actual == status, (actual, payload)
    return json.loads(payload) if payload else None


def create_checkout(demo, *, reveal=False):
    expect_api(demo, 201, "/workspace/projects", method="POST", body={
        "slug": "checkout", "name": "Checkout"
    })
    expect_api(demo, 204, SCOPE + "/members/developer", method="PUT", body={"can_reveal": reveal})
    expect_api(demo, 204, SCOPE + "/members/agent", method="PUT", body={})


def test_credentials_are_versioned_encrypted_and_environment_scoped(demo):
    value = "fake-synthetic-checkout-marker"
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 204, BASE + "/environments/staging", method="PUT")
        expect_api(demo, 200, CATALOGUE, method="PUT", body={
            "value": value, "expected_version": 0,
        })
        expect_api(demo, 409, CATALOGUE, method="PUT", body={
            "value": "fake-stale", "expected_version": 0,
        })
        expect_api(demo, 404, BASE + "/environments/staging/credentials", DEVELOPER)
        expect_api(demo, 403, CATALOGUE + "/reveal", DEVELOPER, "POST")
        expect_api(demo, 403, CATALOGUE + "/reveal", AGENT, "POST")
        expect_api(demo, 204, SCOPE + "/members/developer", method="PUT", body={"can_reveal": True})
        expect_api(demo, 200, CATALOGUE, method="PUT", body={
            "value": value + "-rotated", "expected_version": 1,
        })
        assert expect_api(demo, 200, CATALOGUE + "/reveal", DEVELOPER, "POST") == {
            "version": 2, "value": value + "-rotated",
        }
        status, events = demo.api(SCOPE + "/activity", OWNER)
        assert status == 200
        assert value.encode() not in events
        assert b"credential revealed" in events
    with demo.connect() as db:
        blobs = db.execute("SELECT ciphertext FROM credential_versions").fetchall()
    assert len(blobs) == 2 and all(value.encode() not in row["ciphertext"] for row in blobs)
    with demo.broker():
        assert expect_api(demo, 200, SCOPE + "/credentials", DEVELOPER) == [
            {"alias": "catalogue", "version": 2, "description": "", "retired_at": None}
        ]


def test_old_unused_grants_are_invalidated_on_upgrade(demo_factory):
    demo = demo_factory("old.db")
    demo.migrate("0003")
    import hashlib
    import time
    token = "bk_fake-legacy-token"
    with demo.connect() as database:
        database.execute(
            "INSERT INTO grants (digest,expires_at,scope,actor) VALUES (?,?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), int(time.time()) + 300, "reveal", "owner"),
        )
    demo.migrate()
    with demo.broker():
        expect_api(demo, 401, "/sandbox/reveal", token, "POST")


def test_mcp_and_browser_approval_with_developer_launcher(demo):
    ready = queue.Queue()
    approved = queue.Queue()

    async def scenario():
        env = dict(demo.env, BRIEFKEY_PROJECT="checkout")
        parameters = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "mcp_adapter.py")], cwd=ROOT, env=env,
        )
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert tools == {"request_catalogue_check", "catalogue_check_status", "run_catalogue_check"}
                result = await session.call_tool("request_catalogue_check", {"item": "sku-delayed"})
                assert not result.isError
                request = json.loads(result.content[0].text)
                request_id = request["id"]
                premature = await session.call_tool("run_catalogue_check", {"request_id": request_id})
                assert premature.isError
                ready.put(request_id)
                await asyncio.to_thread(approved.get, True, 15)
                status = await session.call_tool("catalogue_check_status", {"request_id": request_id})
                assert json.loads(status.content[0].text)["state"] == "approved"
                completed = await session.call_tool("run_catalogue_check", {"request_id": request_id})
                assert json.loads(completed.content[0].text) == {
                    "id": request_id, "state": "succeeded", "status": "ok",
                    "item": "sku-delayed", "availability": "backordered",
                }
                assert (await session.call_tool("run_catalogue_check", {"request_id": request_id})).isError

                pending = await session.call_tool("request_catalogue_check", {})
                revoked_id = json.loads(pending.content[0].text)["id"]
                expect_api(demo, 204, SCOPE + "/members/agent", method="DELETE")
                assert not (await session.list_tools()).tools
                expect_api(demo, 204, SCOPE + "/members/agent", method="PUT", body={})
                status = await session.call_tool("catalogue_check_status", {"request_id": revoked_id})
                assert json.loads(status.content[0].text)["state"] == "revoked"

    with demo.broker(), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            owner = browser.new_context().new_page()
            sign_in_workspace(owner, demo.url, OWNER)
            owner.get_by_label("Project name").fill("Checkout")
            owner.get_by_label("Project slug").fill("checkout")
            owner.get_by_role("button", name="Create project").click()
            expect(owner.get_by_role("status")).to_have_text("Project created.")
            owner.get_by_label("Allow developer to reveal values").check()
            owner.get_by_role("button", name="Save membership").click()
            expect(owner.get_by_text("developer · reveal allowed")).to_be_visible()

            owner.get_by_label("Demo account", exact=True).select_option("agent")
            owner.get_by_label("Allow developer to reveal values").uncheck()
            owner.get_by_role("button", name="Save membership").click()
            expect(owner.get_by_role("button", name="Remove agent")).to_be_visible()

            owner.get_by_label("Credential alias").fill("catalogue")
            owner.get_by_label("New dummy credential").fill("fake-catalog-key")
            owner.get_by_role("button", name="Store version").click()
            expect(owner.get_by_text("catalogue · v1", exact=False).first).to_be_visible()

            developer = browser.new_context().new_page()
            sign_in_workspace(developer, demo.url, DEVELOPER)
            expect(developer.get_by_text("catalogue · v1", exact=False)).to_be_visible()
            run = subprocess.run(
                [sys.executable, "briefkey.py", "--project", "checkout", "--credential",
                 "catalogue", "--variable", "CATALOGUE_KEY", "--", sys.executable, "-c",
                 "import os; assert os.environ['CATALOGUE_KEY'] == 'fake-catalog-key'; print('client ready')"],
                input=DEVELOPER + "\n", text=True, capture_output=True, cwd=ROOT, env=demo.env, timeout=10, check=True,
            )
            assert run.stdout.strip() == "client ready"
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                run_agent = pool.submit(lambda: asyncio.run(scenario()))
                try:
                    request_id = ready.get(timeout=15)
                    owner.get_by_role("button", name="Refresh workspace").click()
                    expect(owner.get_by_text(request_id, exact=False).first).to_be_visible()
                    owner.get_by_role("button", name="Approve catalogue check").click()
                    expect(owner.get_by_text("Catalogue check · approved · sku-delayed", exact=False)).to_be_visible()
                finally:
                    approved.put(True)
                run_agent.result(timeout=20)
        finally:
            browser.close()


def sign_in_workspace(page, url, token):
    page.goto(url + "/workspace-ui")
    page.get_by_label("Demo account token").fill(token)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()
