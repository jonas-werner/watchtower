import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from app import storage as s
from app.maintenance import backup_metadata, cleanup_evidence, cleanup_ftp


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path / "state")
    monkeypatch.setattr(s, "LEGACY", tmp_path / "legacy")
    monkeypatch.setattr(s, "CONFIG", tmp_path / "config.json")
    s.CONFIG.write_text(
        json.dumps(
            {
                "cameras": [
                    {"id": "samplecam", "archive_name": "ExampleCam", "name": "Sample camera"}
                ]
            }
        )
    )
    s.init()
    return tmp_path


def test_ftp_cleanup_preserves_recent_uploads_unknown_files_and_symlinks(tmp_path):
    folder = tmp_path / "ftp/cam/events"
    folder.mkdir(parents=True)
    names = [
        "Cam_00_20200101000000.jpg",
        "Cam_00_20200101000001.jpg",
        "Cam_00_20990101000000.jpg",
        "Cam_00_20200101000000.mp4",
        "unknown.jpg",
    ]
    for name in names:
        p = folder / name
        p.write_bytes(b"image")
        os.utime(p, (1, 1))
    os.utime(folder / names[1], None)
    external = tmp_path / "outside.jpg"
    external.write_bytes(b"keep")
    (folder / "Cam_00_20200101000002.jpg").symlink_to(external)
    result = cleanup_ftp(tmp_path / "ftp")
    assert result["deleted"] == 1
    assert not (folder / names[0]).exists()
    assert all((folder / n).exists() for n in names[1:])
    assert external.read_bytes() == b"keep"


def test_new_timelapse_can_be_starred_and_survives_retention(state):
    video = s.STATE / "timelapses/samplecam/2026-10-09.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"video contents")
    partial = video.with_name("2026-10-08.partial.mp4")
    partial.write_bytes(b"incomplete")
    s.scan()
    with s.db() as db:
        rows = db.execute("SELECT * FROM recordings").fetchall()
    assert len(rows) == 1 and rows[0]["camera"] == "ExampleCam"
    identity = rows[0]["id"]
    s.star(identity, True)
    video.unlink()
    s.scan()
    assert s.media(identity).read_bytes() == b"video contents"
    from app.main import recordings

    assert recordings(starred=True)["items"][0]["kind"] == "timelapse"


def test_backup_restores_metadata_and_preserves_source(state):
    s.set_setting("test", {"saved": True})
    target = Path(backup_metadata(s.STATE / "backups"))
    with sqlite3.connect(target / "watchtower.db") as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert json.loads(
            db.execute("SELECT value FROM settings WHERE key='test'").fetchone()[0]
        ) == {"saved": True}
    assert s.setting("test") == {"saved": True}
    assert json.loads((target / "config.json").read_text()) == json.loads(s.CONFIG.read_text())
    assert target.stat().st_mode & 0o777 == 0o700
    assert (target / "watchtower.db").stat().st_mode & 0o777 == 0o600


def test_evidence_cleanup_keeps_recent_and_protected_files(state):
    now = time.time()
    old = now - 91 * 86400
    for key, created in [("old", old), ("new", now)]:
        folder = s.STATE / "events"
        folder.mkdir(exist_ok=True)
        before = folder / (key + "-before.jpg")
        after = folder / (key + "-after.jpg")
        before.write_bytes(b"before")
        after.write_bytes(b"after")
        with s.db() as db:
            db.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                (
                    key,
                    "samplecam",
                    created,
                    "test",
                    "unreviewed",
                    str(before.relative_to(s.STATE)),
                    str(after.relative_to(s.STATE)),
                ),
            )
    protected = s.STATE / "protected/keep.mp4"
    protected.parent.mkdir()
    protected.write_bytes(b"keep")
    os.utime(protected, (old, old))
    cleanup_evidence(now)
    assert not (s.STATE / "events/old-before.jpg").exists()
    assert (s.STATE / "events/new-before.jpg").exists() and protected.exists()


def test_retry_is_explicit_and_rejects_duplicate_queue(state):
    from fastapi import HTTPException

    from app.main import retry_delivery
    from app.parcel_recordings import RecordingReview

    RecordingReview()
    s.set_setting("camera:samplecam", {"delivery": True})
    s.set_setting(
        "rekognition-credentials",
        {"access_key_id": "A" * 20, "secret_access_key": "b" * 40, "region": "us-east-1"},
    )
    video = s.LEGACY / "recordings/test.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"footage")
    with s.db() as db:
        db.execute(
            "INSERT INTO parcel_jobs VALUES (?,?,?,?,?,?)",
            ("job", "samplecam", "recordings/test.mp4", "inconclusive", "{}", time.time()),
        )
    assert retry_delivery("job") == {"state": "queued"}
    with pytest.raises(HTTPException) as exc:
        retry_delivery("job")
    assert exc.value.status_code == 409
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM parcel_calls").fetchone()[0] == 0
