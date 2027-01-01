#!/usr/bin/env python3
"""
Watch each camera's FTP events folder for new MP4 files. When a file's size has been
stable for STABILITY_SECONDS, move it to RECORDINGS_ROOT/recordings/<camera>/yyyy/mm/dd/
with a canonical filename. Idempotent; handles partial uploads by only moving when stable.
"""

import logging
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

HEARTBEAT_PATH = Path("/tmp/heartbeat")

# Config from env
FTP_ROOT = os.environ.get("FTP_ROOT", "/var/ftp")
RECORDINGS_ROOT = os.environ.get("RECORDINGS_ROOT", "/archive")
STABILITY_SECONDS = int(os.environ.get("STABILITY_SECONDS", "45"))
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "10"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


def parse_credentials(creds: str) -> list[str]:
    """Return list of FTP usernames from CAMERA_FTP_CREDENTIALS (user:pass,user:pass,...)."""
    if not creds or not creds.strip():
        return []
    usernames = []
    for pair in creds.strip().split(","):
        pair = pair.strip()
        if ":" in pair:
            user = pair.split(":", 1)[0].strip().strip('"')
            if user:
                usernames.append(user)
    return usernames


def parse_camera_names(camera_names: str) -> dict[str, str]:
    """Return dict ftp_user -> display name from CAMERA_NAMES (user:Name,user:Name,...)."""
    out = {}
    if not camera_names or not camera_names.strip():
        return out
    for pair in camera_names.strip().split(","):
        pair = pair.strip()
        if ":" in pair:
            user, name = pair.split(":", 1)
            user, name = user.strip().strip('"'), name.strip().strip('"')
            if user and name:
                out[user] = name
    return out


# Try to get timestamp from Reolink-style filenames (e.g. 2026_02_24_12_30_45 or 20260224_123045)
REOLINK_DATE = re.compile(
    r"(?:^|_)(\d{4})[-_]?(\d{2})[-_]?(\d{2})[-_]?(\d{2})[-_]?(\d{2})[-_]?(\d{2})"
)


def timestamp_from_filename(path: Path) -> datetime | None:
    """Try to parse a datetime from the filename; return None if not found."""
    name = path.stem
    m = REOLINK_DATE.search(name)
    if m:
        y, mo, d, h, mi, s = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
        except ValueError:
            pass
    return None


def archive_path(camera_name: str, dt: datetime) -> Path:
    """Build destination path: recordings/<camera>/yyyy/mm/dd/<camera>-yyyy-mm-dd-HH-MM-SS.mp4."""
    subdir = RECORDINGS_ROOT.rstrip("/") + "/recordings" + f"/{camera_name}/{dt:%Y/%m/%d}"
    safe_name = re.sub(r"[^\w\-.]", "_", camera_name)
    fname = f"{safe_name}-{dt:%Y-%m-%d-%H-%M-%S}.mp4"
    return Path(subdir) / fname


def publish(source: Path, destination: Path) -> Path:
    """Publish only completed copies. A failed copy leaves the upload in place."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    original = source.stat()
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, suffix=".partial", delete=False
    ) as output:
        partial = Path(output.name)
        try:
            with source.open("rb") as incoming:
                shutil.copyfileobj(incoming, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
            shutil.copystat(source, partial)
            current = source.stat()
            if partial.stat().st_size != original.st_size or (
                original.st_ino,
                original.st_size,
                original.st_mtime_ns,
            ) != (current.st_ino, current.st_size, current.st_mtime_ns):
                raise OSError("Upload changed during copy")
            target = destination
            suffix = 0
            while True:
                try:
                    os.link(partial, target)
                    break
                except FileExistsError:
                    suffix += 1
                    target = destination.with_name(
                        f"{destination.stem}_{suffix}{destination.suffix}"
                    )
            directory = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            partial.unlink(missing_ok=True)
    source.unlink()
    return target


def main() -> None:
    creds = os.environ.get("CAMERA_FTP_CREDENTIALS", "")
    camera_names_str = os.environ.get("CAMERA_NAMES", "")
    usernames = parse_credentials(creds)
    name_map = parse_camera_names(camera_names_str)
    if not usernames:
        usernames = list(name_map)
    if any(
        not re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in [*usernames, *name_map.values()]
    ):
        raise SystemExit("Use only letters, digits, underscores and hyphens for camera identifiers")

    if not usernames:
        log.error("Configure CAMERA_NAMES with upload folder and camera identifier pairs")
        raise SystemExit(1)

    event_dirs = []
    for user in usernames:
        d = Path(FTP_ROOT) / user / "events"
        event_dirs.append((user, d))
        if not d.exists():
            log.warning("Events dir does not exist yet: %s", d)

    def camera_display(user):
        return name_map.get(user, user)

    log.info(
        "Ingest started: RECORDINGS_ROOT=%s, stability=%ss, cameras=%s",
        RECORDINGS_ROOT,
        STABILITY_SECONDS,
        [camera_display(u) for u in usernames],
    )

    # filepath -> {size, last_seen_time}
    pending: dict[str, tuple[tuple[int, int], float]] = {}

    while True:
        HEARTBEAT_PATH.write_text(str(int(time.time())))
        now = time.time()
        for user, events_dir in event_dirs:
            if not events_dir.exists():
                continue
            try:
                for f in events_dir.iterdir():
                    if f.is_symlink() or not f.is_file():
                        continue
                    if f.suffix.lower() != ".mp4":
                        continue
                    key = str(f.resolve())
                    try:
                        stat = f.stat()
                        size = (stat.st_size, stat.st_mtime_ns)
                    except OSError:
                        continue
                    if key in pending:
                        prev_size, last_seen = pending[key]
                        if size != prev_size:
                            pending[key] = (size, now)
                            continue
                        if now - last_seen < STABILITY_SECONDS:
                            continue
                        # Stable: move
                        del pending[key]
                        mtime = f.stat().st_mtime
                        dt = timestamp_from_filename(f) or datetime.fromtimestamp(mtime)
                        camera_name = camera_display(user)
                        dest = archive_path(camera_name, dt)
                        try:
                            dest = publish(f, dest)
                            log.info("Moved %s -> %s", f.name, dest)
                        except OSError as e:
                            log.error("Move failed %s -> %s: %s", f, dest, e)
                    else:
                        pending[key] = (size, now)
            except OSError as e:
                log.debug("Scan %s: %s", events_dir, e)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
