import json
import os
import sqlite3
import time
from datetime import datetime

import pytest

from app import recording_objects as v
from app import storage as s
from app.main import object_events, recordings


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path / "state")
    monkeypatch.setattr(s, "LEGACY", tmp_path / "legacy")
    monkeypatch.setattr(s, "CONFIG", tmp_path / "config.json")
    s.CONFIG.write_text(
        json.dumps({"cameras": [{"id": "cam", "archive_name": "Camera", "name": "Camera"}]})
    )
    s.init()
    for n in range(3):
        p = s.LEGACY / f"recordings/Camera/2026/10/11/Camera-2026-10-11-12-00-0{n}.mp4"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"video")
        os.utime(p, (1, 1))
    s.scan()
    with s.db() as db:
        rows = db.execute("SELECT * FROM recordings ORDER BY captured").fetchall()
    return tmp_path, rows


def test_legacy_import_and_category_union_with_camera_date_filters(archive):
    root, rows = archive
    old = root / "old.db"
    with sqlite3.connect(old) as db:
        db.executescript(
            "CREATE TABLE processed_recordings(path TEXT); CREATE TABLE detections(recording_path TEXT,frame_offset_sec REAL,class_name TEXT,confidence REAL);"
        )
        for i, label in enumerate(("animal", "vehicle", "person")):
            path = rows[i]["path"].removeprefix("recordings/")
            db.execute("INSERT INTO processed_recordings VALUES (?)", (path,))
            db.execute("INSERT INTO detections VALUES (?,5,?,.8)", (path, label))
    v.import_legacy(old)
    v.import_legacy(old)
    assert recordings(categories="animals")["items"][0]["id"] == rows[0]["id"]
    assert (
        recordings(categories="animals,vehicles", camera="Camera", date="2026-10-11")["total"] == 2
    )
    assert recordings(categories="animals", camera="Other")["total"] == 0
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM video_labels").fetchone()[0] == 3


def test_classifier_writes_summary_and_duration_without_altering_video(archive, monkeypatch):
    _, rows = archive
    import cv2
    import numpy as np

    raw = cv2.imencode(".jpg", np.zeros((20, 20, 3), np.uint8))[1].tobytes()
    monkeypatch.setattr(
        v.subprocess,
        "check_output",
        lambda args, **kw: b'{"format":{"duration":"12"}}' if args[0] == "ffprobe" else raw,
    )
    worker = v.VideoClassifier()
    worker.poll(lambda img, classes: [{"class": 16, "label": "dog", "confidence": 0.9}])
    result = recordings(categories="animals")["items"]
    assert len(result) == 1 and result[0]["id"] == rows[2]["id"]
    assert s.source_path(rows[2]).read_bytes() == b"video"
    with s.db() as db:
        assert db.execute("SELECT duration FROM video_analysis").fetchone()[0] == 12


def test_recent_file_is_not_classified(archive, monkeypatch):
    _, rows = archive
    for r in rows:
        os.utime(s.source_path(r), None)

    def fail(*args, **kwargs):
        raise AssertionError("Should not decode an active upload")

    monkeypatch.setattr(v.subprocess, "check_output", fail)
    v.VideoClassifier().poll(fail)
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM video_analysis").fetchone()[0] == 0


def test_snapshot_links_only_to_same_camera_and_actual_interval(archive):
    _, rows = archive
    start = datetime.fromisoformat(rows[0]["captured"]).timestamp()
    with s.db() as db:
        db.execute(
            "INSERT INTO video_analysis(id,state,duration,updated) VALUES (?,'complete',12,?)",
            (rows[0]["id"], time.time()),
        )
        for key, cam, offset in [("match", "cam", 6), ("late", "cam", 20), ("other", "other", 6)]:
            db.execute(
                "INSERT INTO object_events VALUES (?,?,?,?,?)",
                (
                    key,
                    cam,
                    start + offset,
                    json.dumps([{"class": 16, "label": "dog"}]),
                    "unused.jpg",
                ),
            )
    result = {r["id"]: r for r in object_events(categories="animals")}
    assert result["match"]["recording_id"] == rows[0]["id"]
    assert result["late"]["recording_id"] is None and result["other"]["recording_id"] is None
    assert object_events(categories="people") == []


def test_snapshot_video_is_playable_before_classification_and_cached(archive, monkeypatch):
    _, rows = archive
    from app import main

    timestamp = datetime.fromisoformat(rows[2]["captured"]).timestamp() + 0.2
    event = {"camera": "cam", "created": timestamp}
    calls = []

    def probe(args, **kwargs):
        calls.append(args)
        return b'{"format":{"duration":"32"}}'

    monkeypatch.setattr(main.subprocess, "check_output", probe)
    assert main.snapshot_recording(event, probe=True)["recording_id"] == rows[2]["id"]
    assert main.snapshot_recording(event)["recording_id"] == rows[2]["id"]
    assert len(calls) == 1
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM video_analysis").fetchone()[0] == 0


def test_snapshot_does_not_link_to_nonoverlapping_unclassified_video(archive, monkeypatch):
    _, rows = archive
    from app import main

    monkeypatch.setattr(
        main.subprocess, "check_output", lambda *args, **kwargs: b'{"format":{"duration":"10"}}'
    )
    event = {
        "camera": "cam",
        "created": datetime.fromisoformat(rows[2]["captured"]).timestamp() + 60,
    }
    assert main.snapshot_recording(event, probe=True) == {
        "recording_id": None,
        "status": "unavailable",
    }


def test_classification_creates_boxed_preview(archive, monkeypatch):
    _, rows = archive
    import cv2
    import numpy as np

    raw = cv2.imencode(".jpg", np.zeros((100, 100, 3), np.uint8))[1].tobytes()
    monkeypatch.setattr(
        v.subprocess,
        "check_output",
        lambda args, **kw: b'{"format":{"duration":"12"}}' if args[0] == "ffprobe" else raw,
    )
    v.VideoClassifier().poll(
        lambda img, classes: [
            {"class": 16, "label": "dog", "confidence": 0.9, "box": [0.2, 0.3, 0.8, 0.9]}
        ]
    )
    with s.db() as db:
        row = db.execute("SELECT path FROM video_previews WHERE id=?", (rows[2]["id"],)).fetchone()
    image = cv2.imread(str(s.safe(s.STATE, row["path"])))
    assert image is not None and image[30, 20].max() > 80
    from app.main import recording_detection_preview

    assert str(recording_detection_preview(rows[2]["id"]).path) == str(s.safe(s.STATE, row["path"]))
