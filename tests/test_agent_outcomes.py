import concurrent.futures
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

from conftest import AGENT, OWNER
from test_workspace import CATALOGUE, SCOPE, create_checkout, expect_api


def approved_request(demo, value="fake-catalog-key"):
    create_checkout(demo)
    expect_api(demo, 200, CATALOGUE, method="PUT", body={"value": value, "expected_version": 0})
    request = expect_api(demo, 201, SCOPE + "/requests", AGENT, "POST", {"item": "sku-demo"})
    path = SCOPE + "/requests/" + request["id"]
    expect_api(demo, 200, path, method="PUT", body={"state": "approved"})
    return path, request["id"]


@contextmanager
def upstream_returns_error(port, received):
    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.path)
            self.send_error(503)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", port), Upstream) as upstream:
        worker = threading.Thread(target=upstream.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            yield
        finally:
            upstream.shutdown()
            worker.join()


def test_upstream_error_is_terminal_and_status_is_available(demo_factory):
    demo = demo_factory()
    demo.migrate()
    calls = []
    with demo.broker(), upstream_returns_error(demo.upstream_port, calls):
        path, request_id = approved_request(demo)
        expect_api(demo, 502, path + "/execute", AGENT, "POST")
        state = expect_api(demo, 200, path, AGENT)
        assert state["state"] == state["failure_reason"] == "outcome_unknown"
        assert state["finished_at"] >= state["started_at"]
        expect_api(demo, 409, path + "/execute", AGENT, "POST")
        assert calls == ["/catalogue/items/sku-demo"]
        events = expect_api(demo, 200, SCOPE + "/activity?request_id=" + request_id)
        assert [event["action"] for event in events[:2]] == ["operation outcome unknown", "operation started"]


def test_owner_reconciles_interrupted_request_without_reexecution(demo):
    with demo.broker():
        path, request_id = approved_request(demo)
        with demo.connect() as connection:
            connection.execute(
                "UPDATE agent_requests SET state = 'executing', started_at = ? WHERE id = ?",
                (int(time.time()), request_id),
            )
        expect_api(demo, 409, path + "/reconcile", OWNER, "POST")
        expect_api(demo, 403, path + "/reconcile", AGENT, "POST")
        with demo.connect() as connection:
            connection.execute("UPDATE agent_requests SET started_at = 1 WHERE id = ?", (request_id,))
        result = expect_api(demo, 200, path + "/reconcile", OWNER, "POST")
        assert result["state"] == "outcome_unknown"
        assert result == expect_api(demo, 200, path + "/reconcile", OWNER, "POST")
        assert result == expect_api(demo, 200, path, AGENT)
        expect_api(demo, 409, path + "/execute", AGENT, "POST")
        events = expect_api(demo, 200, SCOPE + "/activity?request_id=" + request_id)
        assert [event["action"] for event in events].count("operation outcome unknown") == 1


def test_two_brokers_do_not_redeem_same_approval(demo):
    other = type(demo)(demo.db_path, demo.postgres_url)
    other.env["BRIEFKEY_VAULT_KEY"] = demo.env["BRIEFKEY_VAULT_KEY"]
    other.env["BRIEFKEY_UPSTREAM_PORT"] = str(demo.upstream_port)
    with demo.broker(), other.broker():
        path, request_id = approved_request(demo)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda app: app.api(path + "/execute", AGENT, "POST")[0], (demo, other)))
        assert sorted(results) == [200, 409]
        events = expect_api(demo, 200, SCOPE + "/activity?request_id=" + request_id)
        assert [event["action"] for event in events].count("operation started") == 1
