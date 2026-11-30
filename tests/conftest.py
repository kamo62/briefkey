import http.client
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url

from storage import Database, make_engine

ROOT = Path(__file__).resolve().parents[1]
OWNER = "fake-owner-token"
DEVELOPER = "fake-developer-token"
AGENT = "fake-agent-token"
UPSTREAM_KEY = "fake-test-upstream-marker"


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def service(env, *args):
    with subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def wait_for(process, probe):
    for _ in range(80):
        if process.poll() is not None:
            pytest.fail("Demo process exited during startup")
        try:
            if probe() and process.poll() is None:
                return
        except (OSError, URLError, http.client.HTTPException):
            pass
        time.sleep(0.05)
    pytest.fail("Demo process did not become ready")


class Demo:
    def __init__(self, db_path, postgres_url=None):
        self.db_path = db_path
        self.postgres_url = postgres_url
        self.port = available_port()
        self.upstream_port = available_port()
        while self.upstream_port == self.port:
            self.upstream_port = available_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.env = dict(
            os.environ,
            BRIEFKEY_MODE="enterprise" if postgres_url else "local",
            BRIEFKEY_DB=str(db_path),
            BRIEFKEY_ADMIN_TOKEN=OWNER,
            BRIEFKEY_DEVELOPER_TOKEN=DEVELOPER,
            BRIEFKEY_AGENT_TOKEN=AGENT,
            BRIEFKEY_VAULT_KEY=Fernet.generate_key().decode(),
            BRIEFKEY_DEMO_UPSTREAM_KEY=UPSTREAM_KEY,
            BRIEFKEY_UPSTREAM_PORT=str(self.upstream_port),
            BRIEFKEY_URL=self.url,
        )
        if postgres_url:
            self.env["BRIEFKEY_DATABASE_URL"] = postgres_url.render_as_string(hide_password=False)
        self.opener = build_opener(ProxyHandler({}))

    def api(self, path, token="", method="GET", data=None):
        headers = {"Authorization": f"Bearer {token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            self.url + path, method=method, headers=headers,
            data=None if data is None else json.dumps(data).encode(),
        )
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, response.read()
        except HTTPError as error:
            return error.code, error.read()

    def issue(self, token=DEVELOPER, scope="catalog"):
        status, body = self.api(f"/grants?scope={scope}", token, "POST")
        assert status == 201
        return json.loads(body)["token"]

    @contextmanager
    def connect(self):
        url = self.postgres_url or URL.create("sqlite", database=str(self.db_path))
        engine = make_engine(url, migration=True)
        try:
            with engine.begin() as connection:
                yield Database(connection)
        finally:
            engine.dispose()

    def migrate(self, revision="head"):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=ROOT, env=self.env, check=True,
        )

    @contextmanager
    def broker(self):
        with service(self.env, "-m", "uvicorn", "app:app", "--port", str(self.port)) as process:
            wait_for(process, lambda: self.api("/readyz")[0] == 200)
            yield

    @contextmanager
    def upstream(self):
        def ready():
            connection = http.client.HTTPConnection("127.0.0.1", self.upstream_port, timeout=1)
            try:
                connection.request("GET", "/catalog")
                return connection.getresponse().status == 401
            finally:
                connection.close()

        with service(self.env, "demo_upstream.py") as process:
            wait_for(process, ready)
            yield


def pytest_generate_tests(metafunc):
    if "database_backend" in metafunc.fixturenames:
        backends = ["sqlite"]
        if os.getenv("BRIEFKEY_TEST_POSTGRES_URL"):
            backends.append("postgres")
        metafunc.parametrize("database_backend", backends)


@pytest.fixture
def demo_factory(tmp_path, database_backend):
    if database_backend == "sqlite":
        yield lambda name="test.db": Demo(tmp_path / name)
        return
    url = make_url(os.environ["BRIEFKEY_TEST_POSTGRES_URL"]).set(drivername="postgresql+psycopg")
    schema = "briefkey_test_" + uuid4().hex
    engine = make_engine(url, migration=True)
    try:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
        scoped_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
        yield lambda name="test.db": Demo(tmp_path / name, scoped_url)
    finally:
        with engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        engine.dispose()


@pytest.fixture
def demo(demo_factory):
    instance = demo_factory()
    instance.migrate()
    with instance.upstream():
        yield instance
