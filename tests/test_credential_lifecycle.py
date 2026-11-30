import json

from conftest import AGENT, DEVELOPER, UPSTREAM_KEY
from test_app_sessions import issue_session, store_payments
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def test_restore_creates_new_version_without_exposing_history(demo):
    first = "fake-history-initial"
    rotated = "fake-history-rotated"
    with demo.broker():
        create_checkout(demo, reveal=True)
        expect_api(demo, 200, CATALOGUE, method="PUT", body={
            "value": first, "description": "Development catalogue", "expected_version": 0,
        })
        expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": rotated, "expected_version": 1})
        assert expect_api(demo, 200, SCOPE + "/credentials", DEVELOPER)[0]["description"] == "Development catalogue"
        expect_api(demo, 403, CATALOGUE + "/versions", DEVELOPER)
        expect_api(demo, 409, CATALOGUE + "/restore", method="POST", body={
            "source_version": 1, "expected_version": 1,
        })
        result = expect_api(demo, 200, CATALOGUE + "/restore", method="POST", body={
            "source_version": 1, "expected_version": 2,
        })
        assert result == {"alias": "catalogue", "version": 3, "restored_from": 1}
        history = expect_api(demo, 200, CATALOGUE + "/versions")
        assert [row["version"] for row in history] == [3, 2, 1]
        assert history[0]["restored_from"] == 1
        assert first not in json.dumps(history) and rotated not in json.dumps(history)
        result = expect_api(demo, 200, CATALOGUE + "/reveal", DEVELOPER, "POST")
        assert result == {"value": first, "version": 3}


def test_retirement_blocks_use_and_reactivation_does_not_restore_grants(demo):
    with demo.broker():
        create_checkout(demo, reveal=True)
        store_payments(demo, UPSTREAM_KEY)
        expect_api(demo, 200, CATALOGUE, method="PUT", body={
            "value": "fake-catalog-key", "expected_version": 0,
        })
        request = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST")
        request_path = SCOPE + "/requests/" + request["id"]
        expect_api(demo, 200, request_path, method="PUT", body={"state": "approved"})
        session = issue_session(demo)
        expect_api(demo, 204, CATALOGUE + "/state", method="PUT", body={"retired": True})
        expect_api(demo, 204, SCOPE + "/credentials/payments/state", method="PUT", body={"retired": True})
        assert expect_api(demo, 200, SCOPE + "/credentials", DEVELOPER) == []
        assert len(expect_api(demo, 200, SCOPE + "/credentials")) == 2
        expect_api(demo, 404, CATALOGUE + "/reveal", DEVELOPER, "POST")
        expect_api(demo, 409, SCOPE + "/app-sessions", DEVELOPER, "POST")
        expect_api(demo, 409, SCOPE + "/requests", AGENT, "POST")
        expect_api(demo, 204, CATALOGUE + "/state", method="PUT", body={"retired": False})
        expect_api(demo, 204, SCOPE + "/credentials/payments/state", method="PUT", body={"retired": False})
        expect_api(demo, 401, SCOPE + "/payments/status", session["token"])
        assert expect_api(demo, 200, request_path, AGENT)["state"] == "revoked"
        expect_api(demo, 409, request_path + "/execute", AGENT, "POST")


def test_history_migration_preserves_existing_ciphertext(demo_factory):
    demo = demo_factory("pre-history.db")
    demo.migrate("0007")
    from cryptography.fernet import Fernet

    value = "fake-pre-history-value"
    body = json.dumps(["checkout", "dev", "catalogue", 1, value]).encode()
    blob = Fernet(demo.env["BRIEFKEY_VAULT_KEY"].encode()).encrypt(body)
    with demo.connect() as database:
        database.execute("INSERT INTO projects VALUES ('checkout', 'Checkout')")
        database.execute("INSERT INTO environments VALUES ('checkout', 'dev')")
        database.execute("INSERT INTO credential_versions VALUES ('checkout', 'dev', 'catalogue', 1, ?)", (blob,))
    demo.migrate()
    with demo.broker():
        assert expect_api(demo, 200, CATALOGUE + "/versions") == [
            {"version": 1, "created_at": None, "restored_from": None},
        ]
        assert expect_api(demo, 200, CATALOGUE + "/reveal", method="POST")["value"] == value
