"""Second compatible application using separate URL and credential settings."""

from sample_application import sandbox_status


if __name__ == "__main__":
    print("notifications:", sandbox_status("NOTIFICATIONS_API_URL", "NOTIFICATIONS_API_KEY", "status"))
