"""Shared deployment settings for the web app and CLI."""

import os


def kiosk_enabled() -> bool:
    return os.environ.get("PLAINPUNCH_KIOSK_ENABLED", "1") != "0"
