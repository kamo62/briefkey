"""HTTP settings used by compatible demo applications."""

from dataclasses import dataclass

DEFAULT_APPLICATION = "payments"


@dataclass(frozen=True)
class Adapter:
    name: str
    upstream_scope: str
    url_variable: str
    key_variable: str


ADAPTERS = {
    "payments": Adapter("Payments", "status", "PAYMENTS_API_URL", "PAYMENTS_API_KEY"),
    "notifications": Adapter("Notifications", "notifications", "NOTIFICATIONS_API_URL", "NOTIFICATIONS_API_KEY"),
}
