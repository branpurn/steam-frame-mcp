"""Hands-free PTT trigger helpers: webhook validation and best-effort POST."""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

VALID_CHORDS = ("both_grips", "left_grip_trigger", "right_grip_trigger")
WEBHOOK_ENV = "STEAM_FRAME_MCP_TRIGGER_WEBHOOK_URL"


def validate_webhook_url(url: str | None) -> tuple[bool, str, str]:
    """Return (ok, normalized_url, error). Empty clears the URL."""
    if url is None:
        return True, "", ""
    text = str(url).strip()
    if text == "":
        return True, "", ""
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False, "", "webhook_url must be http:// or https://"
    return True, text, ""


def resolve_webhook_url(preferences: dict[str, Any] | None = None) -> str:
    prefs = preferences or {}
    stored = str(prefs.get("webhook_url") or "").strip()
    if stored:
        ok, text, _ = validate_webhook_url(stored)
        return text if ok else ""
    env = os.environ.get(WEBHOOK_ENV)
    if not env:
        return ""
    ok, text, _ = validate_webhook_url(env)
    return text if ok else ""


def post_trigger_webhook(url: str, payload: dict[str, Any], timeout_s: float = 2.0) -> None:
    ok, text, _ = validate_webhook_url(url)
    if not ok or not text:
        return
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        text,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s):
            pass
    except (OSError, urllib.error.URLError):
        return


def dispatch_trigger_webhooks(url: str, triggers: list[dict[str, Any]]) -> None:
    if not url or not triggers:
        return

    def _run() -> None:
        for item in triggers:
            post_trigger_webhook(url, item)

    threading.Thread(target=_run, daemon=True).start()
