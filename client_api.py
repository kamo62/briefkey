"""Loopback HTTP client for the Briefkey demonstration tools."""

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class BrokerError(RuntimeError):
    """Safe error from the Briefkey client boundary."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def slug(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", value):
        raise ValueError("Use a lowercase project, environment or credential slug")
    return value


def workspace_path(project, environment):
    return f"/workspace/projects/{slug(project)}/environments/{slug(environment)}"


class Broker:
    def __init__(self, token):
        endpoint = os.getenv("BRIEFKEY_URL", "http://127.0.0.1:8765")
        target = urlsplit(endpoint)
        if (
            target.scheme != "http" or target.hostname != "127.0.0.1"
            or target.path not in ("", "/") or target.query or target.fragment
            or target.username is not None or target.password is not None
        ):
            raise BrokerError("The demo broker URL must be http://127.0.0.1:<port>")
        self.url = endpoint.rstrip("/")
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, path, data=None):
        headers = {"Authorization": f"Bearer {self.token}"}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        request = Request(self.url + path, data=body, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=5) as response:
                return json.load(response) if response.status != 204 else None
        except HTTPError as error:
            raise BrokerError(f"Briefkey rejected the request (HTTP {error.code})") from None
        except (URLError, TimeoutError, ValueError):
            raise BrokerError("Briefkey did not return a usable response") from None
