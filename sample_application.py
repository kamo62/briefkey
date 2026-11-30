"""Representative payments application with an existing URL and Bearer contract."""

import http.client
import json
import os
from contextlib import closing
from urllib.parse import urlsplit


def sandbox_status(url_variable, key_variable, action):
    url = urlsplit(os.environ[url_variable])
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("Configure an HTTP or HTTPS application URL")
    connection_type = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    with closing(connection_type(url.hostname, url.port, timeout=5)) as connection:
        connection.request(
            "GET", url.path.rstrip("/") + "/" + action,
            headers={"Authorization": "Bearer " + os.environ[key_variable]},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Sandbox check returned HTTP {response.status}")
        return json.loads(response.read(1024))["status"]


def payments_status():
    return sandbox_status("PAYMENTS_API_URL", "PAYMENTS_API_KEY", "status")


if __name__ == "__main__":
    print("payments:", payments_status())
    print("payments:", payments_status())
