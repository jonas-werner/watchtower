"""Initialize an empty installation without an existing camera system."""

import argparse
import base64
import hashlib
import ipaddress
import json
import os
import secrets
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--host-ip", required=True, help="LAN IP of this server")
args = parser.parse_args()
try:
    ipaddress.IPv4Address(args.host_ip)
except ValueError:
    parser.error("Use an IPv4 address for the server")
root = Path(__file__).resolve().parents[1]
runtime = root / ".runtime"
if runtime.exists() or (root / ".env").exists():
    parser.error("An installation already exists. No files were changed.")
runtime.mkdir(mode=0o700)


def write(path, value):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(value)


write(runtime / "credentials.key", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
# The initializer has no credentials to encrypt and needs only the standard library.
os.environ.pop("WATCHTOWER_KEY_FILE", None)
write(runtime / "config.json", json.dumps({"cameras": [], "mode": "parallel"}))
write(
    runtime / "go2rtc.yaml",
    json.dumps(
        {
            "streams": {},
            "api": {"listen": ":1984"},
            "webrtc": {
                "listen": ":8555",
                "candidates": [args.host_ip + ":8555"],
                "ice_servers": [],
            },
            "log": {"level": "error"},
        }
    ),
)
(runtime / "legacy").mkdir()
(runtime / "models").mkdir(mode=0o700)
(runtime / "incoming").mkdir(mode=0o700)
write(runtime / "ftp.env", "# Set CAMERA_FTP_CREDENTIALS before using the optional FTP server.\n")
write(
    runtime / "ntfy.env",
    "# Optional notification settings. Images and local links default to off.\n",
)
write(root / ".env", f"BIND_ADDRESS={args.host_ip}\nWEB_PORT=8000\nLEGACY_ROOT=./.runtime/legacy\n")
os.environ["STATE_ROOT"] = str(runtime / "state")
sys.path.insert(0, str(root))
from app import storage as s  # noqa: E402  State location must be configured before import.

s.init()
code = secrets.token_urlsafe(18)
s.set_setting(
    "pairing",
    {
        "role": "admin",
        "hash": hashlib.sha256(code.encode()).hexdigest(),
        "expires": time.time() + 86400,
    },
)
write(runtime / "initial-pairing-code", code + "\n")
print("Initialized empty installation. Start with: docker compose up -d --build web stream")
print("To pair your first browser as administrator, run this on the Docker host")
print("from the Watchtower folder containing compose.yaml. The code expires in 24 hours.")
print("cat .runtime/initial-pairing-code")
