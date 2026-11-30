"""Synthetic credentials shared by the two local demo processes."""

import os

CREDENTIALS = {
    "status": os.getenv("BRIEFKEY_DEMO_UPSTREAM_KEY", "fake-payments-key"),
    "catalog": "fake-catalog-key",
    "notifications": "fake-notifications-key",
    "reveal": "fake-local-development-key",
}
