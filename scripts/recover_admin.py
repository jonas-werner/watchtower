"""Issue one local administrator code, invalidating all previous sessions."""

import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path


def recover(database):
    code = secrets.token_urlsafe(18)
    entry = {
        "hash": hashlib.sha256(code.encode()).hexdigest(),
        "expires": time.time() + 900,
        "role": "admin",
    }
    with sqlite3.connect(database.as_uri() + "?mode=rw", uri=True) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM sessions")
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", ("pairing", json.dumps(entry)))
    return code


if __name__ == "__main__":
    database = Path(__file__).resolve().parents[1] / ".runtime/state/watchtower.db"
    if (
        input("Sign out every device and replace pending invitations? Type RESET to continue. ")
        == "RESET"
    ):
        print("Administrator code valid for 15 minutes")
        print(recover(database))
