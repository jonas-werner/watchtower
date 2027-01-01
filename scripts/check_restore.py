"""Check an offline metadata backup and its protected copies without editing them."""

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import storage as s


def verify(backup, media):
    uri = (backup / "watchtower.db").resolve().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Database integrity check failed")
        for key in s.PRIVATE_SETTINGS:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if row:
                s.decode_setting(key, row[0])
        copies = db.execute(
            "SELECT preserved,digest FROM recordings WHERE preserved IS NOT NULL"
        ).fetchall()
    for relative, digest in copies:
        if s.hash_file(s.safe(media, relative)) != digest:
            raise ValueError("Protected media failed verification")
    return len(copies)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("media", type=Path, help="Restored state root containing protected/")
    args = parser.parse_args()
    print("Verified metadata and protected files", verify(args.backup, args.media))
