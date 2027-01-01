"""Prepare an existing state directory for encryption while all services are stopped."""

import base64
import os
import secrets
import sqlite3
from pathlib import Path


def prepare(runtime):
    database = runtime / "state/watchtower.db"
    key = runtime / "credentials.key"
    if not database.is_file():
        raise FileNotFoundError("Expected an existing Watchtower database")
    if not key.exists():
        with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("SELECT 1 FROM settings WHERE value LIKE 'fernet:%' LIMIT 1").fetchone():
                raise RuntimeError("Restore the original credentials key from backup")
        with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            out.write(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    if not key.is_file():
        raise ValueError("Expected a credentials key file")
    for name in ("ntfy.env", "ftp.env"):
        if not (runtime / name).exists():
            (runtime / name).touch(mode=0o600, exist_ok=False)
    for name in ("models", "incoming"):
        (runtime / name).mkdir(mode=0o700, exist_ok=True)


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1] / ".runtime")
    print("Upgrade files ready. Back up the credentials key separately before starting services.")
