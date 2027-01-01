"""Scheduled housekeeping. Deletes only explicitly disposable, expired files."""

import json
import logging
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import storage as s

log = logging.getLogger("maintenance")


def cleanup_ftp(root, now=None):
    now = time.time() if now is None else now
    cutoff = datetime.fromtimestamp(now) - timedelta(days=90)
    count = size = 0
    pattern = re.compile(r"^\w+_\d+_(\d{8})(\d{6})\.jpg$", re.I)
    for p in root.glob("*/events/*"):
        match = pattern.fullmatch(p.name)
        if not match or p.is_symlink() or p.resolve() != p.absolute() or not p.is_file():
            continue
        try:
            captured = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")
            st = p.stat()
            if captured >= cutoff or st.st_mtime >= cutoff.timestamp():
                continue
            p.unlink()
            count += 1
            size += st.st_size
        except (OSError, ValueError):
            continue
    return {"deleted": count, "bytes": size, "days": 90}


def cleanup_evidence(now=None):
    now = time.time() if now is None else now
    cutoff = now - 90 * 86400
    with s.db() as db:
        rows = db.execute(
            "SELECT id,before_path,after_path FROM events WHERE created<?", (cutoff,)
        ).fetchall()
        for row in rows:
            for path in row[1:]:
                s.safe(s.STATE, path).unlink(missing_ok=True)
            db.execute("DELETE FROM events WHERE id=?", (row[0],))
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "parcel_jobs" in tables:
            for row in db.execute(
                "SELECT id FROM parcel_jobs WHERE created<?", (cutoff,)
            ).fetchall():
                folder = s.safe(s.STATE / "parcel-evidence", row[0])
                if folder.exists():
                    shutil.rmtree(folder)
            # Keep job IDs to prevent old recordings being reprocessed and billed.
            db.execute("UPDATE parcel_jobs SET detail='{}' WHERE created<?", (cutoff,))
    for folder in ("parcel-calibration", "previews"):
        for p in (s.STATE / folder).glob("*"):
            if p.is_file() and p.stat().st_mtime < cutoff:
                if folder == "previews":
                    with s.db() as db:
                        row = db.execute(
                            "SELECT starred FROM recordings WHERE id=?", (p.stem,)
                        ).fetchone()
                    if row and row[0]:
                        continue
                p.unlink()


def backup_metadata(root):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    today = datetime.now().strftime("%Y-%m-%d")
    target = root / today
    if target.exists():
        return str(target)
    import tempfile

    temp = Path(tempfile.mkdtemp(prefix=today + "-", suffix=".partial", dir=root))
    with s.db() as src, sqlite3.connect(temp / "watchtower.db") as dst:
        src.backup(dst)
    with sqlite3.connect(temp / "watchtower.db") as db:
        db.execute("DELETE FROM sessions")
        db.execute("DELETE FROM settings WHERE key='pairing'")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup integrity check failed")
    if s.CONFIG.exists():
        config = json.loads(s.CONFIG.read_text())
        fields = ("id", "archive_name", "name", "delivery_capable", "roi")
        cameras = [
            {key: camera[key] for key in fields if key in camera}
            for camera in config.get("cameras", [])
        ]
        (temp / "config.json").write_text(json.dumps({"cameras": cameras}))
    # Stream URLs can contain passwords. Back up imported configuration separately.
    with sqlite3.connect(temp / "watchtower.db") as db:
        db.row_factory = sqlite3.Row
        preserved = [
            dict(r)
            for r in db.execute(
                "SELECT id,preserved,digest,starred FROM recordings WHERE preserved IS NOT NULL"
            )
        ]
    (temp / "media-manifest.json").write_text(json.dumps(preserved, indent=2))
    for p in temp.iterdir():
        p.chmod(0o600)
    temp.rename(target)
    for p in sorted(root.iterdir()):
        if (
            p.is_dir()
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
            and p.name < (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
        ):
            shutil.rmtree(p)
    return str(target)


def cycle():
    report = {"updated": time.time()}
    for name, action in [
        ("ftp_cleanup", lambda: cleanup_ftp(Path("/var/ftp"))),
        ("evidence_cleanup", cleanup_evidence),
        ("metadata_backup", lambda: backup_metadata(s.STATE / "backups")),
    ]:
        try:
            report[name] = {"ok": True, "result": action()}
        except Exception as e:
            report[name] = {"ok": False, "error": type(e).__name__}
            log.warning("%s failed: %s", name, type(e).__name__)
    s.set_setting("maintenance", report)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    os.umask(0o077)
    s.init()
    while True:
        cycle()
        time.sleep(3600)
