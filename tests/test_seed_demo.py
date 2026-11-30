import json
import subprocess
import sys

from conftest import AGENT, DEVELOPER, OWNER, ROOT
from project_manifest import read_manifest
from test_workspace import expect_api

DEMO_SCOPE = "/workspace/projects/briefkey-demo/environments/dev"


def seed(demo, *args, owner=OWNER, **overrides):
    return subprocess.run(
        [sys.executable, "seed_demo.py", *args], cwd=ROOT, env=dict(demo.env, **overrides),
        input=owner + "\n", text=True, capture_output=True, timeout=10,
    )


def test_seed_creates_both_apps_and_a_reviewable_agent_operation(demo, tmp_path):
    manifest = tmp_path / "briefkey.toml"
    with demo.broker():
        denied = seed(demo, "--manifest", str(manifest), owner=DEVELOPER)
        assert denied.returncode == 1 and "HTTP 403" in denied.stderr
        assert not manifest.exists()
        result = seed(demo, "--manifest", str(manifest))
        assert result.returncode == 0, result.stderr
        info = json.loads(result.stdout)
        assert info["applications"] == ["payments", "merchant-notifications"]
        assert info["agent_operation"] == "request_catalogue_check"
        assert "fake-" not in result.stdout
        assert read_manifest(manifest).project == "briefkey-demo"
        assert read_manifest(manifest).application == "merchant-notifications"

        for name in info["applications"]:
            endpoint = DEMO_SCOPE + "/applications/" + name
            grant = expect_api(demo, 201, endpoint + "/sessions", DEVELOPER, "POST")
            assert expect_api(demo, 200, endpoint + "/status", grant["token"]) == {"status": "ok"}
        request = expect_api(demo, 201, DEMO_SCOPE + "/requests", AGENT, "POST", {"item": "sku-demo"})
        path = DEMO_SCOPE + "/requests/" + request["id"]
        expect_api(demo, 200, path, method="PUT", body={"state": "approved"})
        assert expect_api(demo, 200, path + "/execute", AGENT, "POST")["availability"] == "in_stock"

        denied = seed(demo)
        assert denied.returncode == 1 and "HTTP 409" in denied.stderr
        credentials = expect_api(demo, 200, DEMO_SCOPE + "/credentials")
        assert all(item["version"] == 1 for item in credentials)


def test_seed_rejects_existing_manifest_and_non_demo_inputs(demo, tmp_path):
    path = tmp_path / "manifest.toml"
    path.write_text("do not overwrite")
    with demo.broker():
        rejected = seed(demo, "--manifest", str(path))
        assert rejected.returncode == 1
        assert path.read_text() == "do not overwrite"
        denied = seed(demo, BRIEFKEY_DEMO_UPSTREAM_KEY="reject-test-value")
        assert denied.returncode == 1 and "synthetic payments value" in denied.stderr
        assert "reject-test-value" not in denied.stderr
        assert expect_api(demo, 200, "/workspace/projects") == []
