"""Fixed loopback destination for the dummy integration."""

import http.client
import json
import os
from contextlib import closing

from fastapi import HTTPException

PORT = int(os.getenv("BRIEFKEY_UPSTREAM_PORT", "8766"))


class SandboxFailure(HTTPException):
    def __init__(self, reason, detail):
        self.reason = reason
        super().__init__(502, detail)


def request_upstream(path, value):
    if not value.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SandboxFailure("not_sent", "Credential is incompatible with HTTP bearer authentication")
    with closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)) as upstream:
        try:
            upstream.connect()
        except OSError:
            raise SandboxFailure("not_sent", "Sandbox is unreachable") from None
        try:
            upstream.request("GET", path, headers={"Authorization": f"Bearer {value}"})
            response = upstream.getresponse()
            if 400 <= response.status < 500:
                raise SandboxFailure("rejected", "Sandbox rejected the operation")
            if response.status != 200:
                raise SandboxFailure("outcome_unknown", "Sandbox outcome unavailable")
            payload = response.read(1025)
            if len(payload) > 1024:
                raise SandboxFailure("outcome_unknown", "Sandbox response was too large")
            return json.loads(payload)
        except (OSError, ValueError, http.client.HTTPException):
            raise SandboxFailure("outcome_unknown", "Sandbox outcome unavailable") from None


def call_sandbox(scope, value):
    if request_upstream(f"/{scope}", value) != {"status": "ok"}:
        raise SandboxFailure("outcome_unknown", "Sandbox returned an invalid result")
