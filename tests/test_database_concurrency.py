import concurrent.futures
import json

from conftest import DEVELOPER, OWNER, Demo
from test_app_sessions import store_payments
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def test_concurrent_migration_commands_advance_one_schema(demo_factory):
    demo = demo_factory("parallel-migration.db")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(demo.migrate)
        second = workers.submit(demo.migrate)
        first.result(timeout=15)
        second.result(timeout=15)
    with demo.connect() as connection:
        rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()
        assert len(rows) == 1
    with demo.broker():
        assert demo.api("/readyz")[0] == 200
        create_checkout(demo)


def test_concurrent_writes_keep_version_and_activity_consistent(demo):
    second = Demo(demo.db_path, demo.postgres_url)
    second.env["BRIEFKEY_VAULT_KEY"] = demo.env["BRIEFKEY_VAULT_KEY"]
    values = ["fake-race-first", "fake-race-second"]

    def write(attempt):
        broker, value = attempt
        status, _ = broker.api(CATALOGUE, OWNER, "PUT", {"value": value, "expected_version": 0})
        return status, value

    with demo.broker(), second.broker():
        create_checkout(demo, reveal=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(workers.map(write, zip((demo, second), values, strict=True)))
        assert sorted(status for status, _ in outcomes) == [200, 409]
        winning_value = next(value for status, value in outcomes if status == 200)
        assert expect_api(demo, 200, CATALOGUE + "/reveal", DEVELOPER, "POST") == {
            "value": winning_value, "version": 1,
        }
        events = expect_api(demo, 200, SCOPE + "/activity?action=credential%20version%20stored")
        assert len(events) == 1 and events[0]["version"] == 1
        assert all(value not in json.dumps(events) for value in values)


def test_transaction_failure_never_returns_unlogged_secret(demo):
    value = "fake-reveal-must-have-audit"
    with demo.broker():
        create_checkout(demo, reveal=True)
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": value, "expected_version": 0})
        with demo.connect() as connection:
            connection.execute("ALTER TABLE workspace_events RENAME TO withheld_events")
        status, body = demo.api(CATALOGUE + "/reveal", DEVELOPER, "POST")
        assert status == 503 and value.encode() not in body
        assert b"workspace_events" not in body
        with demo.connect() as connection:
            connection.execute("ALTER TABLE withheld_events RENAME TO workspace_events")
        assert expect_api(demo, 200, CATALOGUE + "/reveal", DEVELOPER, "POST")["value"] == value
        assert len(expect_api(demo, 200, SCOPE + "/activity?action=credential%20revealed")) == 1


def test_revocation_audit_failure_rolls_back_membership_and_sessions(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        session = expect_api(demo, 201, SCOPE + "/app-sessions", DEVELOPER, "POST")
        with demo.connect() as connection:
            connection.execute("ALTER TABLE workspace_events RENAME TO withheld_events")
        expect_api(demo, 503, SCOPE + "/members/developer", method="DELETE")
        with demo.connect() as connection:
            connection.execute("ALTER TABLE withheld_events RENAME TO workspace_events")
        expect_api(demo, 200, SCOPE + "/payments/status", session["token"])
        expect_api(demo, 204, SCOPE + "/members/developer", method="DELETE")
        expect_api(demo, 401, SCOPE + "/payments/status", session["token"])


def test_sqlite_readiness_does_not_create_replacement_database(demo):
    if demo.postgres_url is not None:
        return
    with demo.broker():
        assert demo.api("/readyz")[0] == 200
        moved = demo.db_path.with_suffix(".stopped")
        demo.db_path.rename(moved)
        try:
            assert demo.api("/readyz")[0] == 503
            assert not demo.db_path.exists()
        finally:
            moved.rename(demo.db_path)
        assert demo.api("/readyz")[0] == 200


def test_postgres_connection_settings_do_not_affect_local_mode(demo_factory):
    demo = demo_factory()
    if demo.postgres_url is None:
        demo.env["BRIEFKEY_DATABASE_URL"] = "postgresql://nobody@127.0.0.1:1/unavailable"
    demo.migrate()
    with demo.broker():
        assert demo.api("/readyz")[0] == 200
