import json
import subprocess
import sys

from conftest import AGENT, ROOT
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def run_doctor(demo):
    return subprocess.run(
        [sys.executable, "database_doctor.py"], cwd=ROOT, env=demo.env,
        capture_output=True, text=True, timeout=15,
    )


def test_doctor_identifies_unreadable_or_misplaced_rows_without_mutation(demo):
    marker = "fake-doctor-credential"
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": marker, "expected_version": 0})
        pending = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST")
    healthy = run_doctor(demo)
    assert healthy.returncode == 0, healthy.stderr
    before = json.loads(healthy.stdout)
    assert before["backend"] == ("postgresql" if demo.postgres_url else "sqlite")
    assert before["status"] == "ok"
    assert before["checked"]["credential_versions_checked"] == 1
    assert marker not in healthy.stdout

    with demo.connect() as db:
        ciphertext = db.execute("SELECT ciphertext FROM credential_versions").fetchone()["ciphertext"]
        db.execute(
            """INSERT INTO credential_versions (project, environment, alias, version, ciphertext)
               VALUES ('checkout', 'dev', 'lost-alias', 1, ?)""",
            (ciphertext,),
        )
        db.execute("INSERT INTO credential_aliases VALUES ('checkout', 'dev', 'empty-alias', '', NULL)")
        db.execute("INSERT INTO workspace_members VALUES ('checkout', 'dev', 'dev_invalid', FALSE)")
        db.execute("UPDATE agent_requests SET state = 'executing', started_at = 1 WHERE id = ?", (pending["id"],))
    unhealthy = run_doctor(demo)
    assert unhealthy.returncode == 2, unhealthy.stderr
    result = json.loads(unhealthy.stdout)
    assert result["status"] == "needs_attention"
    assert result["findings"] == {
        "foreign_key_violations": 0,
        "unreadable_versions": 1,
        "aliases_without_versions": 1,
        "versions_without_aliases": 1,
        "memberships_without_active_account": 1,
        "requests_requiring_reconciliation": 1,
    }
    assert result["checked"]["credential_versions_checked"] == 2
    for text in (marker, "checkout", "lost-alias", pending["id"]):
        assert text not in unhealthy.stdout + unhealthy.stderr
    assert json.loads(run_doctor(demo).stdout) == result


def test_doctor_fails_for_missing_schema(demo_factory):
    demo = demo_factory("unmigrated.db")
    result = run_doctor(demo)
    assert result.returncode == 1
    assert "migrate the selected database" in result.stderr
    assert not demo.db_path.exists()
