"""Typed operation shared by the broker and the dummy catalogue."""

import re
from urllib.parse import quote

from fastapi import HTTPException

from upstream import SandboxFailure, request_upstream

ITEM_PATTERN = r"^sku-[a-z0-9-]{1,32}$"
DEFAULT_ITEM = "sku-demo"
DEMO_ITEMS = {
    DEFAULT_ITEM: "in_stock",
    "sku-delayed": "backordered",
}


def demo_availability(item):
    return DEMO_ITEMS.get(item, "not_found")


def check_availability(item, credential):
    if not re.fullmatch(ITEM_PATTERN, item):
        raise HTTPException(409, "Invalid catalogue item in the approved request")
    body = request_upstream("/catalogue/items/" + quote(item, safe=""), credential)
    if (
        not isinstance(body, dict) or body.get("item") != item
        or body.get("availability") not in ("in_stock", "backordered", "not_found")
    ):
        raise SandboxFailure("outcome_unknown", "Catalogue returned an invalid result")
    return body["availability"]
