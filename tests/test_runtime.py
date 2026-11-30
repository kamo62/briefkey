import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request

from conftest import OWNER, ROOT


def test_server_refuses_unmigrated_database(demo_factory):
    demo = demo_factory("missing.db")
    attempt = subprocess.run(
        [sys.executable, "-m", "uvicorn", "app:app", "--port", str(demo.port)],
        cwd=ROOT, env=demo.env, text=True, capture_output=True, timeout=10,
    )
    assert attempt.returncode != 0
    assert "alembic upgrade head" in attempt.stderr
    assert not demo.db_path.exists()


def test_local_host_and_response_headers(demo):
    with demo.broker():
        request = Request(demo.url + "/workspace-ui", headers={"Host": "outside.invalid"})
        try:
            with demo.opener.open(request, timeout=2):
                raise AssertionError("Unexpected non-local host accepted")
        except HTTPError as error:
            assert error.code == 400

        request = Request(demo.url + "/project", headers={"Authorization": "bearer " + OWNER})
        with demo.opener.open(request, timeout=2) as response:
            assert response.status == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_locked_version_is_exposed_in_api(demo):
    import json
    import tomllib

    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    with demo.broker():
        status, document = demo.api("/openapi.json")
        assert status == 200
        assert json.loads(document)["info"]["version"] == version == "0.1.1"


def test_api_validation_does_not_reflect_credential_input(demo):
    from test_workspace import CATALOGUE, create_checkout

    with demo.broker():
        create_checkout(demo)
        value = "fake-secret-" + "0123456789" * 500
        status, response = demo.api(
            CATALOGUE, OWNER, "PUT", {"value": value, "expected_version": 0},
        )
        assert status == 422
        assert value.encode() not in response and b"fake-secret-" not in response
