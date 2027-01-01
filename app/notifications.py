"""Best-effort delivery alerts sent through ntfy.

Notification configuration is intentionally environment-only: database settings
record delivery state, never an ntfy topic token or endpoint credentials.
"""

import os
import time
import urllib.parse
import urllib.request
from email.header import Header

from . import storage as s


def _config():
    # Retain the legacy variable name so the prior server-only configuration
    # can be reused unchanged. NTFY_TOPIC is accepted for new deployments.
    topic = os.environ.get("DELIVERY_NTFY_TOPIC", os.environ.get("NTFY_TOPIC", "")).strip()
    endpoint = os.environ.get("NTFY_URL", "https://ntfy.sh").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(endpoint)
    if not topic or parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return endpoint, topic


def report_configuration():
    """Persist only non-secret operational state for the web status page."""
    existing = s.setting("notifications", {})
    s.set_setting(
        "notifications",
        {
            **existing,
            "configured": bool(_config()),
            "updated": time.time(),
        },
    )


def _cooldown():
    try:
        return max(0, int(os.environ.get("DELIVERY_NOTIFY_COOLDOWN", "1800")))
    except ValueError:
        return 1800


def notify_delivery(camera, labels, event_id):
    """Send one alert for a saved parcel-review event; never disrupt detection."""
    config = _config()
    if not config:
        report_configuration()
        return False
    endpoint, topic = config
    now = time.time()
    existing = s.setting("notifications", {})
    if now - existing.get("last_attempt", 0) < _cooldown():
        return False
    names = ", ".join(labels) or "parcel"
    message = " ".join(f"Delivery detected at {camera}: {names}.".split())
    base = os.environ.get("DELIVERY_WEB_BASE_URL", "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    image_url = None
    if (
        os.getenv("NTFY_INCLUDE_LINK") == "1"
        and parsed.scheme in ("http", "https")
        and parsed.netloc
        and not parsed.username
        and not parsed.password
    ):
        image_url = base + "/api/events/" + urllib.parse.quote(str(event_id), safe="") + "/after"
        message += " After image (local): " + image_url
    headers = {
        "Title": "Delivery detected",
        "Tags": "package",
        "Priority": "high",
        "Content-Type": "text/plain; charset=utf-8",
    }
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    if image_url:
        headers["Click"] = image_url
    attachment_error = None
    try:
        if os.getenv("NTFY_INCLUDE_IMAGE") != "1":
            data = message.encode("utf-8")
        else:
            data, attachment_error = _attachment(event_id, headers, message)
        method = "PUT" if headers["Content-Type"] == "image/jpeg" else "POST"
        request = urllib.request.Request(
            endpoint + "/" + urllib.parse.quote(topic, safe=""),
            data=data,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(request, timeout=15):
            pass
    except Exception as exc:
        s.set_setting(
            "notifications",
            {
                "configured": True,
                "updated": now,
                "last_attempt": now,
                "last_error": type(exc).__name__,
            },
        )
        return False
    s.set_setting(
        "notifications",
        {
            "configured": True,
            "updated": now,
            "last_attempt": now,
            "last_delivery": now,
            "last_error": None,
            "last_event": event_id,
            "attachment_error": attachment_error,
        },
    )
    return True


def _attachment(event_id, headers, message):
    attachment_error = None
    with s.db() as db:
        event = db.execute("SELECT after_path FROM events WHERE id=?", (event_id,)).fetchone()
    try:
        if event is None:
            raise FileNotFoundError("Delivery event unavailable")
        data = s.safe(s.STATE, event["after_path"]).read_bytes()
        if not data:
            raise ValueError("Empty delivery image")
    except (OSError, ValueError) as exc:
        # Keep the alert and permanent local link if an attachment is unavailable.
        attachment_error = type(exc).__name__
        data = (message + " Image attachment unavailable.").encode("utf-8")
    else:
        headers["Content-Type"] = "image/jpeg"
        headers["Filename"] = "delivery-after.jpg"
        # urllib uses Latin-1 headers; ntfy supports RFC 2047 for Unicode.
        headers["Message"] = Header(message, "utf-8", maxlinelen=100000).encode()
    return data, attachment_error
