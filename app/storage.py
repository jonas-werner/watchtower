"""Isolated metadata and verified preservation; never writes to the legacy archive."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

STATE = Path(os.environ.get("STATE_ROOT", "./.runtime/state")).resolve()
LEGACY = Path(os.environ.get("LEGACY_ROOT", "./.runtime/legacy")).resolve()
CONFIG = Path(os.environ.get("CONFIG_PATH", "./.runtime/config.json"))
LOCK = threading.RLock()


def config(include_retired=False):
    base = (
        json.loads(CONFIG.read_text()) if CONFIG.exists() else {"cameras": [], "mode": "parallel"}
    )
    entries = setting("camera-registry", {})
    retired = set(setting("retired-cameras", []))
    merged = {c["id"]: c for c in base["cameras"]}
    merged.update(entries)
    base["cameras"] = [c for c in merged.values() if include_retired or c["id"] not in retired]
    return base


@contextmanager
def db():
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(STATE / "watchtower.db", timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    STATE.chmod(0o700)
    if os.environ.get("WATCHTOWER_KEY_FILE"):
        credential_cipher()
    with db() as c:
        (STATE / "watchtower.db").chmod(0o600)
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS recordings (
          id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, camera TEXT NOT NULL,
          captured TEXT NOT NULL, bytes INTEGER NOT NULL, kind TEXT NOT NULL,
          starred INTEGER NOT NULL DEFAULT 0, preserved TEXT, digest TEXT,
          present INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS video_previews (id TEXT PRIMARY KEY,path TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS video_metadata (id TEXT PRIMARY KEY,duration REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS video_analysis (id TEXT PRIMARY KEY,state TEXT NOT NULL,duration REAL,updated REAL,attempts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS video_labels (recording_id TEXT,category TEXT,label TEXT,offset REAL,confidence REAL,PRIMARY KEY(recording_id,category,label,offset));
        CREATE INDEX IF NOT EXISTS video_label_category ON video_labels(category,recording_id);
        CREATE INDEX IF NOT EXISTS rec_date ON recordings(captured DESC);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
          id TEXT PRIMARY KEY, camera TEXT NOT NULL, created REAL NOT NULL,
          reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unreviewed',
          before_path TEXT NOT NULL, after_path TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS object_events (id TEXT PRIMARY KEY, camera TEXT NOT NULL, created REAL NOT NULL, detections TEXT NOT NULL, image_path TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit (created REAL NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
        """)

        c.execute("BEGIN IMMEDIATE")
        if "role" not in {r[1] for r in c.execute("PRAGMA table_info(sessions)")}:
            c.execute("ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'viewer'")
            # Existing paired devices were all administrators.
            c.execute("UPDATE sessions SET role='admin'")
        for key in PRIVATE_SETTINGS:
            row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if row:
                value = decode_setting(key, row[0])
                if not row[0].startswith("fernet:"):
                    c.execute(
                        "UPDATE settings SET value=? WHERE key=?", (encode_setting(key, value), key)
                    )

        columns = {row[1] for row in c.execute("PRAGMA table_info(recordings)")}
        if "released_at" not in columns:
            c.execute("ALTER TABLE recordings ADD COLUMN released_at REAL")
        if "modified" not in columns:
            c.execute("ALTER TABLE recordings ADD COLUMN modified REAL")
        c.execute(
            "CREATE INDEX IF NOT EXISTS rec_modified ON recordings(camera,kind,present,modified)"
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS rec_camera_date ON recordings(camera,kind,captured DESC)"
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS rec_timelapses ON recordings(path) WHERE present=1 AND kind='timelapse'"
        )
        c.execute("CREATE INDEX IF NOT EXISTS events_date ON object_events(created DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS delivery_date ON events(created DESC, id DESC)")
        # Give copies unstarred before this migration the same recovery grace period.
        c.execute(
            "UPDATE recordings SET released_at=? WHERE starred=0 AND preserved IS NOT NULL AND released_at IS NULL",
            (time.time(),),
        )


def release_expired_copies(now=None):
    now = time.time() if now is None else now
    with LOCK, db() as c:
        rows = c.execute(
            "SELECT * FROM recordings WHERE starred=0 AND preserved IS NOT NULL AND released_at<=?",
            (now - 86400,),
        ).fetchall()
        for r in rows:
            original = source_path(r)
            exists = original.is_file()
            try:
                age = (
                    datetime.fromtimestamp(now).date()
                    - datetime.fromisoformat(r["captured"]).date()
                ).days
            except ValueError:
                continue
            minimum = 90 if r["kind"] == "timelapse" else 7
            if not exists and age < minimum:
                continue
            # If the original exists, discard only the redundant copy. Otherwise
            # the released copy follows archive expiry, respecting the age floor.
            safe(STATE, r["preserved"]).unlink(missing_ok=True)
            c.execute(
                "UPDATE recordings SET preserved=NULL,digest=NULL,released_at=NULL,present=? WHERE id=?",
                (int(exists), r["id"]),
            )
            c.execute(
                "INSERT INTO audit VALUES (?,?,?)",
                (
                    now,
                    "release-unstarred-copy",
                    json.dumps({"id": r["id"], "original_present": exists}),
                ),
            )


PRIVATE_SETTINGS = ("camera-registry", "rekognition-credentials")


def credential_cipher():
    from cryptography.fernet import Fernet

    path = Path(os.environ.get("WATCHTOWER_KEY_FILE", ".runtime/credentials.key"))
    if not path.is_file():
        raise RuntimeError(
            "Missing credentials key. Restore the original key before starting Watchtower."
        )
    return Fernet(path.read_bytes().strip())


def encode_setting(key, value):
    raw = json.dumps(value)
    if key in PRIVATE_SETTINGS:
        return "fernet:" + credential_cipher().encrypt(raw.encode()).decode()
    return raw


def decode_setting(key, raw):
    if key in PRIVATE_SETTINGS and raw.startswith("fernet:"):
        raw = credential_cipher().decrypt(raw[len("fernet:") :].encode())
    return json.loads(raw)


def setting(key, default=None):
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return decode_setting(key, row[0]) if row else default


def set_setting(key, value):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, encode_setting(key, value)))


def audit(action, detail):
    with db() as c:
        c.execute("INSERT INTO audit VALUES (?,?,?)", (time.time(), action, json.dumps(detail)))


def safe(root, relative):
    root = root.resolve()
    p = (root / relative).resolve()
    if not p.is_relative_to(root) or p == root:
        raise ValueError("Path outside storage")
    return p


def source_path(row):
    return (
        safe(STATE, row["path"][6:])
        if row["path"].startswith("state:")
        else safe(LEGACY, row["path"])
    )


class ArchiveIndex:
    """Reuse completed folder listings, with periodic reconciliation of in-place edits."""

    def __init__(self):
        self.folders = {}
        self.next_full = 0

    def refresh(self):
        now = time.monotonic()
        full = now >= self.next_full
        folders = {}
        rows = []
        removed = set()

        def visit(folder, root, kind):
            if folder.is_symlink():
                return
            try:
                stamp = folder.stat().st_mtime_ns
            except FileNotFoundError:
                return
            old = self.folders.get(folder)
            if not full and old and old[0] == stamp:
                folders[folder] = old
                children = old[1]
            else:
                ids, children = set(), []
                for path in folder.iterdir():
                    if path.is_symlink():
                        continue
                    if path.is_dir():
                        children.append(path)
                        continue
                    if path.suffix != ".mp4" or not path.is_file():
                        continue
                    try:
                        st = path.stat()
                        rel = str(path.relative_to(LEGACY))
                        safe(LEGACY, rel)
                    except (FileNotFoundError, ValueError):
                        continue
                    if time.time() - st.st_mtime < 180:
                        stamp = None  # Revisit uploads even if only their contents change.
                    camera = path.relative_to(root).parts[0]
                    captured = path.stem + "T00:00:00"
                    if kind == "recording":
                        m = re.search(r"-(\d{4}-\d{2}-\d{2})-(\d{2})-(\d{2})-(\d{2})", path.name)
                        captured = (
                            f"{m[1]}T{m[2]}:{m[3]}:{m[4]}"
                            if m
                            else datetime.fromtimestamp(st.st_mtime).isoformat()
                        )
                    identity = hashlib.sha256(rel.encode()).hexdigest()[:24]
                    ids.add(identity)
                    rows.append((identity, rel, camera, captured, st.st_size, kind, st.st_mtime))
                if old:
                    removed.update(old[2] - ids)
                folders[folder] = stamp, children, ids
            for child in children:
                visit(child, root, kind)

        for kind, root in [
            ("recording", LEGACY / "recordings"),
            ("timelapse", LEGACY / "timelapse"),
        ]:
            visit(root, root, kind)
        for missing in self.folders.keys() - folders.keys():
            removed.update(self.folders[missing][2])
        _save_scan(rows, removed, full)
        self.folders = folders
        if full:
            self.next_full = now + 3600


def scan():
    """Force a complete archive reconciliation."""
    ArchiveIndex().refresh()


def _save_scan(rows, removed, full):
    cameras = {c["id"]: c["archive_name"] for c in config(include_retired=True)["cameras"]}
    for p in (STATE / "timelapses").glob("*/*.mp4"):
        if p.is_symlink() or p.name.endswith(".partial.mp4"):
            continue
        try:
            datetime.strptime(p.stem, "%Y-%m-%d")
            rel = "state:" + str(p.relative_to(STATE))
            rows.append(
                (
                    hashlib.sha256(rel.encode()).hexdigest()[:24],
                    rel,
                    cameras.get(p.parent.name, p.parent.name),
                    p.stem + "T00:00:00",
                    p.stat().st_size,
                    "timelapse",
                    p.stat().st_mtime,
                )
            )
        except (OSError, ValueError):
            continue
    with LOCK, db() as c:
        query = "SELECT id FROM recordings WHERE present=1"
        if not full:
            query += " AND kind='timelapse' AND path LIKE 'state:%'"
        current = {row[0] for row in rows}
        removed.update(row[0] for row in c.execute(query) if row[0] not in current)
        c.executemany("UPDATE recordings SET present=0 WHERE id=?", ((key,) for key in removed))
        c.executemany(
            """INSERT INTO recordings(id,path,camera,captured,bytes,kind,modified) VALUES (?,?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET present=1, bytes=excluded.bytes, modified=excluded.modified,
            camera=excluded.camera, captured=excluded.captured
          WHERE present=0 OR bytes!=excluded.bytes OR modified IS NOT excluded.modified
            OR camera!=excluded.camera OR captured!=excluded.captured""",
            rows,
        )
    set_setting("last_scan", time.time())


def recording(rec_id):
    with db() as c:
        r = c.execute("SELECT * FROM recordings WHERE id=?", (rec_id,)).fetchone()
    if not r:
        raise FileNotFoundError("Recording not found")
    return dict(r)


def media(rec_id):
    r = recording(rec_id)
    p = safe(STATE, r["preserved"]) if r["preserved"] else source_path(r)
    if not p.is_file():
        raise FileNotFoundError("Recording expired from the original archive")
    return p


def star(rec_id, enabled):
    with LOCK:
        r = recording(rec_id)
        if not enabled:
            # Remove protection now; cleanup releases the copy after a 24-hour grace period.
            with db() as c:
                c.execute(
                    "UPDATE recordings SET starred=0,released_at=coalesce(released_at,?) WHERE id=?",
                    (time.time(), rec_id),
                )
            audit("unstar", {"id": rec_id, "eligible_for_retention": True})
            return recording(rec_id)
        if r["preserved"]:
            target = safe(STATE, r["preserved"])
            if not target.exists() or hash_file(target) != r["digest"]:
                raise ValueError("Protected copy failed verification; original is unchanged")
        else:
            source = source_path(r)
            folder = STATE / "protected"
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{rec_id}.mp4"
            tmp = target.with_suffix(".partial")
            try:
                # Opening first keeps the source readable if legacy retention unlinks it mid-copy.
                with source.open("rb") as src:
                    before = os.fstat(src.fileno())
                    if shutil.disk_usage(STATE).free - before.st_size < 2 * 1024**3:
                        raise ValueError("Not enough free space to safely protect this recording")
                    digest = hashlib.sha256()
                    with tmp.open("wb") as dst:
                        while chunk := src.read(1024 * 1024):
                            dst.write(chunk)
                            digest.update(chunk)
                        dst.flush()
                        os.fsync(dst.fileno())
                    after = os.fstat(src.fileno())
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise ValueError(
                            "Recording changed during copy; try again after upload finishes"
                        )
                if tmp.stat().st_size != before.st_size or hash_file(tmp) != digest.hexdigest():
                    raise ValueError("Protected copy verification failed")
                os.replace(tmp, target)
                fd = os.open(folder, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                with db() as c:
                    c.execute(
                        "UPDATE recordings SET preserved=?,digest=? WHERE id=?",
                        (str(target.relative_to(STATE)), digest.hexdigest(), rec_id),
                    )
            finally:
                tmp.unlink(missing_ok=True)
        with db() as c:
            c.execute("UPDATE recordings SET starred=1,released_at=NULL WHERE id=?", (rec_id,))
        # Keep a small preview too, so old thumbnail cleanup does not erase saved previews.
        try:
            from PIL import Image

            rel = Path(r["path"])
            thumb = (
                safe(LEGACY, str(Path("thumbnails") / Path(*rel.parts[1:]).with_suffix(".jpg")))
                if r["kind"] == "recording"
                else safe(LEGACY, str(rel.with_suffix(".jpg")))
            )
            previews = STATE / "previews"
            previews.mkdir(exist_ok=True)
            with Image.open(thumb) as img:
                img.thumbnail((640, 480))
                img.convert("RGB").save(previews / f"{rec_id}.jpg", "JPEG", quality=72)
        except (OSError, ValueError):
            pass
        audit("star", {"id": rec_id, "verified": True})
        return recording(rec_id)


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while b := f.read(1024 * 1024):
            h.update(b)
    return h.hexdigest()
