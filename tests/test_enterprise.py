import json
import subprocess
import sys

import pytest

from conftest import AGENT, DEVELOPER, OWNER, ROOT, Demo
from test_app_sessions import issue_session, store_payments
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


@pytest.mark.parametrize(("mode", "url", "message"), [
    ("enterpise", "", "BRIEFKEY_MODE must be local or enterprise"),
    ("enterprise", "", "requires a valid PostgreSQL BRIEFKEY_DATABASE_URL"),
    ("enterprise", "sqlite:///reject.db", "requires an explicit PostgreSQL database"),
    ("enterprise", "postgresql://postgres@127.0.0.1:1/test", "alembic upgrade head"),
])
def test_enterprise_misconfiguration_does_not_use_sqlite(tmp_path, mode, url, message):
    demo = Demo(tmp_path / "fallback.db")
    demo.migrate()
    env = dict(demo.env, BRIEFKEY_MODE=mode, BRIEFKEY_DATABASE_URL=url)
    attempt = subprocess.run(
        [sys.executable, "-m", "uvicorn", "app:app", "--port", str(demo.port)],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=10,
    )
    assert attempt.returncode != 0
    if url.startswith("postgresql"):
        assert "Install the enterprise dependency" in attempt.stderr or message in attempt.stderr
        assert url not in attempt.stderr
    else:
        assert message in attempt.stderr


def test_enterprise_cutover_keeps_history_but_requires_new_grants(demo_factory, tmp_path):
    target = demo_factory()
    if target.postgres_url is None:
        pytest.skip("Set BRIEFKEY_TEST_POSTGRES_URL to exercise the cutover")
    source = Demo(tmp_path / "source.db")
    source.migrate()
    target.migrate()
    marker = "fake-only-catalogue-key"
    with source.broker():
        create_checkout(source, reveal=True)
        expect_api(source, 200, CATALOGUE, method="PUT", body={"value": marker, "expected_version": 0})
        store_payments(source)
        app_session = issue_session(source)
        legacy = source.issue(OWNER)
        pending = expect_api(source, 201, SCOPE + "/requests", AGENT, "POST", {"item": "sku-demo"})
        approval = SCOPE + "/requests/" + pending["id"]
        expect_api(source, 200, approval, method="PUT", body={"state": "approved"})
        invite = expect_api(source, 201, SCOPE + "/invites", method="POST", body={"display_name": "Existing developer"})
        developer = expect_api(
            source, 201, "/workspace/invite-acceptance", OWNER, "POST", {"token": invite["token"]},
        )
        outstanding = expect_api(source, 201, SCOPE + "/invites", method="POST", body={"display_name": "New invite"})
        source_events = expect_api(source, 200, SCOPE + "/activity")

    def cutover(*options, key=source.env["BRIEFKEY_VAULT_KEY"]):
        env = dict(target.env, BRIEFKEY_VAULT_KEY=key)
        return subprocess.run(
            [sys.executable, "database_transfer.py", "--source", str(source.db_path), *options],
            cwd=ROOT, env=env, text=True, capture_output=True, timeout=15,
        )

    report = cutover()
    assert report.returncode == 0, report.stderr
    checked = json.loads(report.stdout)
    assert checked["mode"] == "check"
    assert checked["tables"]["credential_versions"] == {"rows": 2, "revoked": 0}
    assert checked["tables"]["agent_requests"] == {"rows": 1, "revoked": 1}
    assert marker not in report.stdout and outstanding["token"] not in report.stdout
    with target.connect() as connection:
        assert connection.execute("SELECT slug FROM projects").fetchall() == []
    failure = cutover("--apply", key=target.env["BRIEFKEY_VAULT_KEY"])
    assert failure.returncode == 1 and "cannot be decrypted" in failure.stderr
    with target.connect() as connection:
        assert connection.execute("SELECT slug FROM projects").fetchall() == []

    applied = cutover("--apply")
    assert applied.returncode == 0, applied.stderr
    assert json.loads(applied.stdout)["tables"] == checked["tables"]
    assert "Target must be empty" in cutover("--apply").stderr
    target.env["BRIEFKEY_VAULT_KEY"] = source.env["BRIEFKEY_VAULT_KEY"]
    with target.broker(), target.upstream():
        assert expect_api(target, 200, SCOPE + "/activity") == source_events
        expect_api(target, 401, "/sandbox/catalog", legacy, "POST")
        expect_api(target, 401, SCOPE + "/payments/status", app_session["token"])
        expect_api(target, 401, "/workspace/invite-acceptance", OWNER, "POST", {"token": outstanding["token"]})
        assert expect_api(target, 200, approval, AGENT)["state"] == "revoked"
        assert expect_api(target, 200, "/workspace/identity", developer["token"])["actor"] == developer["actor"]
        assert expect_api(target, 200, CATALOGUE + "/reveal", DEVELOPER, "POST")["value"] == marker
        assert expect_api(target, 200, SCOPE + "/activity")[0]["id"] == source_events[0]["id"] + 1
        issued = issue_session(target)
        assert expect_api(target, 200, SCOPE + "/payments/status", issued["token"]) == {"status": "ok"}
    with source.broker():
        assert expect_api(source, 200, approval, AGENT)["state"] == "approved"
        assert expect_api(source, 200, SCOPE + "/activity") == source_events


def test_database_error_hides_connection_secret(tmp_path):
    demo = Demo(tmp_path / "unused.db")
    marker = "fake-dsn-marker-never-print"
    env = dict(
        demo.env,
        BRIEFKEY_MODE="enterprise",
        BRIEFKEY_DATABASE_URL=f"postgresql://test:{marker}@127.0.0.1:1/dummy",
    )
    for command in (
        ["-m", "alembic", "upgrade", "head"],
        ["-m", "uvicorn", "app:app", "--port", str(demo.port)],
    ):
        result = subprocess.run(
            [sys.executable, *command], cwd=ROOT, env=env,
            text=True, capture_output=True, timeout=10,
        )
        assert result.returncode != 0
        assert marker not in result.stderr + result.stdout
        assert not demo.db_path.exists()


def test_database_mode_defaults_to_local(tmp_path, monkeypatch):
    from storage import database_url

    monkeypatch.delenv("BRIEFKEY_MODE", raising=False)
    monkeypatch.setenv("BRIEFKEY_DB", str(tmp_path / "default.db"))
    assert database_url(create=True).database == str(tmp_path / "default.db")
