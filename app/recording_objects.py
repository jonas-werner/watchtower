"""Local video classification; archive files remain read-only."""

import hashlib
import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

from . import storage as s
from .objects import GROUPS


def category(cls):
    return next((k for k, v in GROUPS.items() if cls in v), None)


def import_legacy(path):
    if (
        not s.setting("last_scan")
        or s.setting("legacy-classifications-imported")
        or not path.is_file()
    ):
        return
    mapping = {"person": "people", "vehicle": "vehicles", "animal": "animals"}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as old, s.db() as db:
        for row in old.execute("SELECT path FROM processed_recordings"):
            identity = hashlib.sha256(
                ("recordings/" + row[0].replace("\\", "/").strip("/")).encode()
            ).hexdigest()[:24]
            if not db.execute("SELECT 1 FROM recordings WHERE id=?", (identity,)).fetchone():
                continue
            db.execute(
                "INSERT OR IGNORE INTO video_analysis(id,state,updated) VALUES (?,'complete',?)",
                (identity, time.time()),
            )
            for offset, label, confidence in old.execute(
                "SELECT frame_offset_sec,class_name,confidence FROM detections WHERE recording_path=?",
                (row[0],),
            ):
                if label in mapping:
                    db.execute(
                        "INSERT OR IGNORE INTO video_labels VALUES (?,?,?,?,?)",
                        (identity, mapping[label], label, offset, confidence),
                    )
    s.set_setting("legacy-classifications-imported", True)


class VideoClassifier:
    def __init__(self):
        self.next_poll = 0

    def poll(self, detect):
        if time.time() < self.next_poll:
            return
        self.next_poll = time.time() + 10
        import_legacy(
            Path(os.environ.get("LEGACY_CLASSIFIER_DB", "/legacy-classifier/securitycam.db"))
        )
        with s.db() as db:
            rows = db.execute(
                """SELECT r.*,a.state AS analysis_state FROM recordings r LEFT JOIN video_analysis a ON a.id=r.id
                LEFT JOIN video_previews p ON p.id=r.id
                WHERE r.kind='recording' AND r.present=1 AND (a.id IS NULL OR (a.attempts<3 AND
                ((a.state='failed' AND a.updated<?) OR (a.state='complete' AND p.id IS NULL AND (a.attempts=0 OR a.updated<?)))))
                ORDER BY (a.id IS NULL) DESC,r.captured DESC LIMIT 20""",
                (time.time() - 300, time.time() - 300),
            ).fetchall()
        for row in rows:
            path = s.source_path(row)
            try:
                st = path.stat()
                if time.time() - st.st_mtime < 60:
                    continue
                signature = (st.st_size, st.st_mtime_ns)
                info = json.loads(
                    subprocess.check_output(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_entries",
                            "format=duration",
                            "-of",
                            "json",
                            str(path),
                        ],
                        timeout=20,
                    )
                )
                duration = float(info["format"]["duration"])
                if duration <= 0:
                    raise ValueError("Invalid duration")
                offsets = [t for t in (5.0, 7.0, 10.0) if t < duration - 0.1] or [duration / 2]
                labels = []
                best_image = None
                best_detections = []
                import cv2
                import numpy as np

                for offset in offsets:
                    raw = subprocess.check_output(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-threads",
                            "1",
                            "-ss",
                            str(offset),
                            "-i",
                            str(path),
                            "-frames:v",
                            "1",
                            "-vf",
                            "scale=960:-2",
                            "-f",
                            "image2pipe",
                            "-vcodec",
                            "mjpeg",
                            "-threads",
                            "1",
                            "-",
                        ],
                        timeout=25,
                    )
                    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                    if image is None:
                        raise ValueError("Frame unavailable")
                    detections = detect(image, sorted({x for v in GROUPS.values() for x in v}))
                    if best_image is None or len(detections) > len(best_detections):
                        best_image = image.copy()
                        best_detections = detections
                    for d in detections:
                        group = category(d["class"])
                        if group:
                            labels.append((row["id"], group, d["label"], offset, d["confidence"]))
                current = path.stat()
                if signature != (current.st_size, current.st_mtime_ns):
                    continue
                h, w = best_image.shape[:2]
                for d in best_detections:
                    if "box" not in d:
                        continue
                    x1, y1, x2, y2 = d["box"]
                    a, b = (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h))
                    cv2.rectangle(best_image, a, b, (230, 180, 130), 2)
                    cv2.putText(
                        best_image,
                        d["label"],
                        (a[0], max(16, a[1] - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.6,
                        (230, 180, 130),
                        2,
                    )
                folder = s.STATE / "video-previews"
                folder.mkdir(exist_ok=True)
                target = folder / (row["id"] + ".jpg")
                temp = target.with_suffix(".partial.jpg")
                if not cv2.imwrite(str(temp), best_image, [cv2.IMWRITE_JPEG_QUALITY, 85]):
                    raise OSError("Preview write failed")
                temp.replace(target)
                with s.db() as db:
                    if row["analysis_state"] != "complete":
                        db.executemany(
                            "INSERT OR REPLACE INTO video_labels VALUES (?,?,?,?,?)", labels
                        )
                    db.execute(
                        "INSERT OR REPLACE INTO video_previews VALUES (?,?)",
                        (row["id"], str(target.relative_to(s.STATE))),
                    )
                    db.execute(
                        "INSERT INTO video_analysis(id,state,duration,updated) VALUES (?,'complete',?,?) ON CONFLICT(id) DO UPDATE SET state='complete',duration=excluded.duration,updated=excluded.updated",
                        (row["id"], duration, time.time()),
                    )
                s.set_setting(
                    "video-classifier",
                    {"updated": time.time(), "state": "running", "last_recording": row["id"]},
                )
            except Exception as exc:
                with s.db() as db:
                    db.execute(
                        "INSERT INTO video_analysis(id,state,updated,attempts) VALUES (?,'failed',?,1) ON CONFLICT(id) DO UPDATE SET state=CASE WHEN video_analysis.state='complete' THEN 'complete' ELSE 'failed' END,updated=excluded.updated,attempts=attempts+1",
                        (row["id"], time.time()),
                    )
                s.set_setting(
                    "video-classifier",
                    {"updated": time.time(), "state": "retrying", "error": type(exc).__name__},
                )
            return
