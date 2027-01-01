#!/usr/bin/env python3
"""
Retention cleanup: keeps recordings/thumbnails trimmed to a target free-space percentage
(oldest day first), with a minimum-age safety floor that is never crossed even under
disk pressure. Timelapse and delivery-event snapshots are lightweight and use a separate
fixed archive window instead, since they aren't what fills the disk.
"""

import logging
import os
import re
import shutil
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

RECORDINGS_ROOT = Path(os.environ.get("RECORDINGS_ROOT", "/archive"))
RETENTION_MIN_FREE_PERCENT = float(os.environ.get("RETENTION_MIN_FREE_PERCENT", "10"))
RETENTION_MIN_DAYS = int(os.environ.get("RETENTION_MIN_DAYS", "7"))
RETENTION_ARCHIVE_DAYS = int(os.environ.get("RETENTION_ARCHIVE_DAYS", "90"))
RETENTION_CHECK_INTERVAL = int(os.environ.get("RETENTION_CHECK_INTERVAL", "300"))
DRY_RUN = os.environ.get("RETENTION_DRY_RUN", "true").strip().lower() not in ("0", "false", "no")
CLASSIFIER_DB_PATH = os.environ.get("CLASSIFIER_DB_PATH", "/data/securitycam.db")


def _prune_empty(dir_path: Path, stop_at: Path) -> None:
    """Remove now-empty ancestor dirs up to (but not including) stop_at."""
    d = dir_path
    while d != stop_at and d.exists() and d.is_dir() and not any(d.iterdir()):
        parent = d.parent
        d.rmdir()
        d = parent


def find_all_dates(root: Path) -> set[date]:
    """Return every yyyy/mm/dd date present under any camera in recordings/."""
    recordings = root / "recordings"
    dates: set[date] = set()
    if not recordings.exists():
        return dates
    for camera_dir in recordings.iterdir():
        if not camera_dir.is_dir():
            continue
        for y_dir in camera_dir.iterdir():
            if not y_dir.is_dir() or not re.match(r"^\d{4}$", y_dir.name):
                continue
            for m_dir in y_dir.iterdir():
                if not m_dir.is_dir() or not re.match(r"^\d{2}$", m_dir.name):
                    continue
                for d_dir in m_dir.iterdir():
                    if not d_dir.is_dir() or not re.match(r"^\d{2}$", d_dir.name):
                        continue
                    try:
                        dates.add(date(int(y_dir.name), int(m_dir.name), int(d_dir.name)))
                    except ValueError:
                        continue
    return dates


def delete_day(root: Path, day: date, dry_run: bool) -> list[str]:
    """Delete recordings/<camera>/yyyy/mm/dd and the matching thumbnails dir for every
    camera that has this date. Returns the camera/yyyy/mm/dd prefixes removed."""
    recordings = root / "recordings"
    thumbnails = root / "thumbnails"
    y, m, d = f"{day.year:04d}", f"{day.month:02d}", f"{day.day:02d}"
    deleted_prefixes: list[str] = []
    if not recordings.exists():
        return deleted_prefixes

    for camera_dir in recordings.iterdir():
        if not camera_dir.is_dir():
            continue
        rec_day_dir = camera_dir / y / m / d
        if not rec_day_dir.is_dir():
            continue
        prefix = f"{camera_dir.name}/{y}/{m}/{d}"
        if dry_run:
            log.info("[DRY-RUN] Would delete recordings/%s", prefix)
        else:
            files = list(rec_day_dir.iterdir())
            if any(f.suffix.lower() != ".mp4" or not f.is_file() for f in files):
                log.warning("Skipping day with an unfinished upload or unrelated file")
                continue
            for f in files:
                f.unlink()
            rec_day_dir.rmdir()
            _prune_empty(rec_day_dir.parent, camera_dir)
            log.info("Deleted recordings/%s", prefix)
        deleted_prefixes.append(prefix)

        thumb_day_dir = thumbnails / camera_dir.name / y / m / d
        if thumb_day_dir.is_dir():
            if dry_run:
                log.info("[DRY-RUN] Would delete thumbnails/%s", prefix)
            else:
                for f in thumb_day_dir.iterdir():
                    f.unlink()
                thumb_day_dir.rmdir()
                _prune_empty(thumb_day_dir.parent, thumbnails / camera_dir.name)
                log.info("Deleted thumbnails/%s", prefix)

    return deleted_prefixes


def enforce_disk_space(
    root: Path, min_free_percent: float, min_days: int, dry_run: bool
) -> list[str]:
    """Delete the oldest recording day repeatedly until free space >= target, stopping
    early if the only recordings left are within the min_days safety floor."""
    all_deleted: list[str] = []
    floor_date = (datetime.now() - timedelta(days=min_days)).date()

    while True:
        usage = shutil.disk_usage(root)
        free_pct = usage.free / usage.total * 100
        if free_pct >= min_free_percent:
            break

        dates = find_all_dates(root)
        if not dates:
            log.warning(
                "Free space %.1f%% is below target %.1f%%, but no recordings remain to delete",
                free_pct,
                min_free_percent,
            )
            break

        oldest = min(dates)
        if oldest >= floor_date:
            log.warning(
                "Free space %.1f%% is below target %.1f%%, but the oldest remaining "
                "recordings (%s) are within the %d-day safety floor — not deleting further",
                free_pct,
                min_free_percent,
                oldest,
                min_days,
            )
            break

        log.info(
            "Free space %.1f%% below target %.1f%%: deleting oldest day %s",
            free_pct,
            min_free_percent,
            oldest,
        )
        removed = delete_day(root, oldest, dry_run)
        if not removed:
            break
        all_deleted.extend(removed)

        if dry_run:
            log.info(
                "[DRY-RUN] Stopping after one simulated day-deletion to avoid an infinite loop"
            )
            break

    return all_deleted


def cleanup_timelapse(root: Path, cutoff: datetime, dry_run: bool) -> None:
    """Delete timelapse/<camera>/YYYY-MM-DD.mp4 and .jpg older than cutoff."""
    timelapse = root / "timelapse"
    if not timelapse.exists():
        return
    for camera_dir in timelapse.iterdir():
        if not camera_dir.is_dir():
            continue
        for f in camera_dir.iterdir():
            if not f.is_file():
                continue
            m = re.match(r"^(\d{4})-(\d{2})-(\d{2})\.(mp4|jpg)$", f.name)
            if not m:
                continue
            try:
                dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if dt.date() >= cutoff.date():
                continue
            if dry_run:
                log.info("[DRY-RUN] Would delete timelapse/%s/%s", camera_dir.name, f.name)
            else:
                f.unlink()
                log.info("Deleted timelapse/%s/%s", camera_dir.name, f.name)


def cleanup_delivery_events(root: Path, cutoff: datetime, dry_run: bool) -> None:
    """Delete delivery/events/YYYY-MM-DD*.jpg older than cutoff. Never touch reference.jpg / reference_empty.jpg."""
    events = root / "delivery" / "events"
    if not events.exists():
        return
    for f in events.iterdir():
        if not f.is_file() or not f.suffix.lower() == ".jpg":
            continue
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", f.name)
        if not m:
            continue
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if dt.date() >= cutoff.date():
            continue
        if dry_run:
            log.info("[DRY-RUN] Would delete delivery/events/%s", f.name)
        else:
            f.unlink()
            log.info("Deleted delivery/events/%s", f.name)


def cleanup_classifier_db(db_path: Path, deleted_prefixes: list[str], dry_run: bool) -> None:
    """Remove processed_recordings and detections for deleted recording path prefixes."""
    if not db_path.exists() or dry_run or not deleted_prefixes:
        return
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            for prefix in deleted_prefixes:
                like = prefix + "/%"
                cur = conn.execute("DELETE FROM detections WHERE recording_path LIKE ?", (like,))
                d = cur.rowcount
                cur = conn.execute("DELETE FROM processed_recordings WHERE path LIKE ?", (like,))
                r = cur.rowcount
                if d or r:
                    log.info(
                        "Classifier DB: removed %d recordings, %d detections for %s", r, d, prefix
                    )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        log.warning("Classifier DB cleanup failed: %s", e)


def run_space_cleanup() -> None:
    deleted = enforce_disk_space(
        RECORDINGS_ROOT, RETENTION_MIN_FREE_PERCENT, RETENTION_MIN_DAYS, DRY_RUN
    )
    if deleted:
        cleanup_classifier_db(Path(CLASSIFIER_DB_PATH), deleted, DRY_RUN)


def run_archive_cleanup() -> None:
    cutoff = datetime.now() - timedelta(days=RETENTION_ARCHIVE_DAYS)
    log.info(
        "Archive cleanup: timelapse/delivery events older than %s (%d days)",
        cutoff.date(),
        RETENTION_ARCHIVE_DAYS,
    )
    cleanup_timelapse(RECORDINGS_ROOT, cutoff, DRY_RUN)
    cleanup_delivery_events(RECORDINGS_ROOT, cutoff, DRY_RUN)


def main() -> None:
    log.info(
        "Retention started: root=%s, target_free=%.0f%%, min_days_floor=%d, "
        "archive_days=%d, check_interval=%ss, dry_run=%s",
        RECORDINGS_ROOT,
        RETENTION_MIN_FREE_PERCENT,
        RETENTION_MIN_DAYS,
        RETENTION_ARCHIVE_DAYS,
        RETENTION_CHECK_INTERVAL,
        DRY_RUN,
    )

    run_space_cleanup()
    run_archive_cleanup()
    next_archive_run = time.time() + 86400

    while True:
        Path("/tmp/heartbeat").write_text(str(int(time.time())))
        try:
            run_space_cleanup()
        except Exception:
            log.exception("Space-based cleanup failed")

        if time.time() >= next_archive_run:
            try:
                run_archive_cleanup()
            except Exception:
                log.exception("Archive cleanup failed")
            next_archive_run = time.time() + 86400

        time.sleep(RETENTION_CHECK_INTERVAL)


if __name__ == "__main__":
    main()
