"""Shared server-side Rekognition configuration. Never return credentials to clients."""

import os

from . import storage as s

KEY = "rekognition-credentials"
POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "WatchtowerParcelLabelDetection",
            "Effect": "Allow",
            "Action": "rekognition:DetectLabels",
            "Resource": "*",
        }
    ],
}


def credentials():
    return s.setting(KEY, {})


def status():
    value = credentials()
    return {
        "registered": all(value.get(k) for k in ("access_key_id", "secret_access_key", "region")),
        "region": value.get("region", ""),
        "policy": POLICY,
    }


def import_environment():
    # Run in the detector, where the legacy env file is available. Never
    # overwrite a registration or an explicit removal made through the UI.
    value = {
        "access_key_id": os.environ.get("AWS_ACCESS_KEY_ID", ""),
        "secret_access_key": os.environ.get("AWS_SECRET_ACCESS_KEY", ""),
        "region": os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION", ""),
        "session_token": os.environ.get("AWS_SESSION_TOKEN", ""),
    }
    if all(value[k] for k in ("access_key_id", "secret_access_key", "region")):
        with s.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES (?,?)", (KEY, s.encode_setting(KEY, value))
            )
