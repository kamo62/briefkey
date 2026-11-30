"""Loopback-only demo service with a synthetic credential."""

import json
import os
import re
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer

from catalogue import ITEM_PATTERN, demo_availability
from demo_credentials import CREDENTIALS


class Sandbox(BaseHTTPRequestHandler):
    def do_GET(self):
        scope = self.path.removeprefix("/")
        if scope == "notifications/status":
            scope = "notifications"
        body = {"status": "ok"}
        if self.path.startswith("/catalogue/items/"):
            item = self.path.removeprefix("/catalogue/items/")
            if not re.fullmatch(ITEM_PATTERN, item):
                self.send_error(404)
                return
            scope = "catalog"
            body = {"item": item, "availability": demo_availability(item)}
        if scope == "reveal" or scope not in CREDENTIALS:
            self.send_error(404)
            return
        received = self.headers.get("Authorization", "").encode()
        if not secrets.compare_digest(received, f"Bearer {CREDENTIALS[scope]}".encode()):
            self.send_error(401)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.getenv("BRIEFKEY_UPSTREAM_PORT", "8766"))), Sandbox).serve_forever()
