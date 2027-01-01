"""Bounded recording-based parcel review. Original footage is read-only."""

import json
import os
import subprocess
import time

import cv2
import numpy as np

from . import rekognition_settings as rekognition
from . import storage as s
from .notifications import notify_delivery, report_configuration

LABELS = {
    "package",
    "parcel",
    "cardboard",
    "cardboard box",
    "box",
    "carton",
    "shipping box",
    "envelope",
    "plastic bag",
    "paper bag",
}


def features(image):
    gray = cv2.cvtColor(cv2.resize(image, (320, 240)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    return gray - cv2.GaussianBlur(gray, (0, 0), 9)


def stable_frames(images):
    """Select a majority that agrees, allowing one obstructed endpoint sample."""
    detail = [features(img) for img in images]
    pairs = [
        (float((np.abs(detail[i] - detail[j]) > 12).mean()), i, j)
        for i in range(len(images))
        for j in range(i + 1, len(images))
    ]
    score, i, j = min(pairs)
    if score > 0.025:
        return [], score
    return [images[i], images[j]], score


def compare(starts, ends):
    """Require agreement in at least two samples at each endpoint."""
    starts, sa = stable_frames(starts)
    ends, sb = stable_frames(ends)
    unstable = max(sa, sb)
    if not starts or not ends:
        return {
            "decision": "inconclusive",
            "reason": "No agreeing start/end views",
            "unstable": unstable,
        }
    before = np.median([features(x) for x in starts], axis=0)
    after = np.median([features(x) for x in ends], axis=0)
    changes = np.abs(after - before) > 14
    mask = cv2.morphologyEx(changes.astype("uint8"), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    largest = max(stats[1:, cv2.CC_STAT_AREA], default=0) / mask.size
    fraction = float(mask.mean())
    decision = "candidate" if largest >= 0.002 and 0.004 <= fraction <= 0.35 else "unchanged"
    if fraction > 0.35:
        decision = "inconclusive"
    return {
        "decision": decision,
        "changed": fraction,
        "largest": float(largest),
        "unstable": unstable,
    }


def recognition_roi(roi):
    """Include context around the zone so large parcels are not cut in half."""
    x, y, w, h = roi
    left, top = max(0, x - w / 2), max(0, y - h / 2)
    return [left, top, min(1, x + 1.5 * w) - left, min(1, y + 1.5 * h) - top]


def samples(path, roi, *, context=False):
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
    if not np.isfinite(duration) or duration < 8:
        raise ValueError("Recording too short for separate start/end samples")
    frames = []
    contextual = []
    for t in [0.5, 1.5, 2.5, duration - 3, duration - 2, duration - 1]:
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-threads",
                "1",
                "-ss",
                str(t),
                "-i",
                str(path),
                "-frames:v",
                "1",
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
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Frame unavailable")
        h, w = img.shape[:2]
        x, y, rw, rh = roi
        crop = img[int(y * h) : int((y + rh) * h), int(x * w) : int((x + rw) * w)]
        if not crop.size:
            raise ValueError("Empty delivery area")
        frames.append(crop)
        if context:
            x, y, rw, rh = recognition_roi(roi)
            contextual.append(img[int(y * h) : int((y + rh) * h), int(x * w) : int((x + rw) * w)])
    if context:
        return frames[:3], frames[3:], contextual[:3], contextual[3:]
    return frames[:3], frames[3:]


def counts(response):
    return {
        lab["Name"].lower(): len(lab.get("Instances") or []) or 1
        for lab in response.get("Labels", [])
        if lab["Name"].lower() in LABELS and lab.get("Confidence", 0) >= 75
    }


def reserve_call():
    """Reserve before network I/O; failures count, SDK retries disabled."""
    limit = int(os.environ.get("PARCEL_TRIAL_CALL_LIMIT", "0"))
    day = time.strftime("%Y-%m-%d")
    with s.db() as db:
        db.execute("BEGIN IMMEDIATE")
        total = db.execute("SELECT count(*) FROM parcel_calls").fetchone()[0]
        daily = db.execute("SELECT count(*) FROM parcel_calls WHERE day=?", (day,)).fetchone()[0]
        monthly = db.execute(
            "SELECT count(*) FROM parcel_calls WHERE day LIKE ?", (day[:7] + "%",)
        ).fetchone()[0]
        month_limit = int(os.environ.get("PARCEL_MONTHLY_CALL_LIMIT", "100"))
        if (
            (limit >= 0 and total >= limit)
            or daily >= int(os.environ.get("PARCEL_DAILY_CALL_LIMIT", "20"))
            or monthly >= month_limit
        ):
            raise RuntimeError("AWS call limit reached")
        db.execute("INSERT INTO parcel_calls(day,created) VALUES (?,?)", (day, time.time()))


def recognize(image):
    import boto3
    from botocore.config import Config

    credentials = rekognition.credentials()
    if not rekognition.status()["registered"]:
        raise RuntimeError("Rekognition credentials are not registered")
    reserve_call()
    raw = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    client = boto3.client(
        "rekognition",
        region_name=credentials["region"],
        aws_access_key_id=credentials["access_key_id"],
        aws_secret_access_key=credentials["secret_access_key"],
        aws_session_token=credentials.get("session_token") or None,
        config=Config(connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1}),
    )
    response = client.detect_labels(Image={"Bytes": raw}, MaxLabels=50, MinConfidence=75)
    return {k: response[k] for k in ("Labels", "LabelModelVersion") if k in response}


class RecordingReview:
    def __init__(self):
        rekognition.import_environment()
        with s.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS parcel_jobs (
                id TEXT PRIMARY KEY, camera TEXT, path TEXT, state TEXT, detail TEXT, created REAL);
                CREATE TABLE IF NOT EXISTS parcel_calls (day TEXT, created REAL);""")
            # Never retry a possibly billed call after a crash.
            db.execute(
                "UPDATE parcel_jobs SET state='inconclusive',detail=? WHERE state='processing'",
                (json.dumps({"reason": "Worker interrupted; automatic retry suppressed"}),),
            )
        self.started = s.setting("parcel-recordings-start")
        if self.started is None:
            self.started = time.time()
            s.set_setting("parcel-recordings-start", self.started)
        self.observed = {}
        self.next_poll = 0
        report_configuration()

    def poll(self, save_event):
        if time.time() < self.next_poll:
            return
        self.next_poll = time.time() + 15
        for cam in s.config()["cameras"]:
            key = cam["id"]
            settings = s.setting("camera:" + key, {})
            if not settings.get("delivery"):
                continue
            if not rekognition.status()["registered"]:
                s.set_setting(
                    "detector:" + key,
                    {
                        "message": "Register AWS Rekognition credentials in System settings",
                        "updated": time.time(),
                    },
                )
                continue
            with s.db() as db:
                pending = db.execute(
                    """
                    SELECT r.id,r.path,j.state FROM recordings r
                    LEFT JOIN parcel_jobs j ON j.id=r.id
                    WHERE r.camera=? AND r.kind='recording' AND r.present=1 AND r.modified>=?
                      AND (j.id IS NULL OR j.state='queued')
                    ORDER BY r.modified LIMIT 64
                """,
                    (cam["archive_name"], self.started),
                ).fetchall()
            for row in pending:
                identity = row["id"]
                job = row["state"]
                path = s.safe(s.LEGACY, row["path"])
                try:
                    st = path.stat()
                except FileNotFoundError:
                    self.observed.pop(identity, None)
                    continue
                if st.st_mtime < self.started:
                    continue
                signature = (st.st_size, st.st_mtime_ns)
                previous = self.observed.get(identity)
                if previous is None or previous[0] != signature:
                    self.observed[identity] = (signature, time.time())
                    continue
                if time.time() - previous[1] < 30 or time.time() - st.st_mtime < 30:
                    continue
                with s.db() as db:
                    if job:
                        result = db.execute(
                            "UPDATE parcel_jobs SET state='processing' WHERE id=? AND state='queued'",
                            (identity,),
                        )
                    else:
                        result = db.execute(
                            "INSERT OR IGNORE INTO parcel_jobs VALUES (?,?,?,?,?,?)",
                            (
                                identity,
                                key,
                                str(path.relative_to(s.LEGACY)),
                                "processing",
                                "{}",
                                time.time(),
                            ),
                        )
                    if not result.rowcount:
                        continue
                detail = {}
                try:
                    roi = settings.get("roi", cam.get("roi", [0.3, 0.62, 0.4, 0.37]))
                    starts, ends, context_starts, context_ends = samples(path, roi, context=True)
                    current = path.stat()
                    if (current.st_size, current.st_mtime_ns) != signature:
                        raise ValueError("Recording changed during analysis")
                    detail = compare(starts, ends)
                    if detail["decision"] == "candidate":
                        # Keep actual images (not synthetic medians) for recognition and review.
                        before_zone, after_zone = (
                            stable_frames(starts)[0][0],
                            stable_frames(ends)[0][0],
                        )
                        before = context_starts[
                            next(i for i, img in enumerate(starts) if img is before_zone)
                        ]
                        after = context_ends[
                            next(i for i, img in enumerate(ends) if img is after_zone)
                        ]
                        detail["recognition_roi"] = recognition_roi(roi)
                        evidence = s.STATE / "parcel-evidence" / identity
                        evidence.mkdir(parents=True, exist_ok=True)
                        for name, img in [("before", before), ("after", after)]:
                            if not cv2.imwrite(str(evidence / (name + ".jpg")), img):
                                raise OSError("Evidence write failed")
                        detail["after_labels"] = recognize(after)
                        ending = counts(detail["after_labels"])
                        if not ending:
                            detail["decision"] = "no_parcel"
                        else:
                            detail["before_labels"] = recognize(before)
                            beginning = counts(detail["before_labels"])
                            added = [
                                name for name, n in ending.items() if n > beginning.get(name, 0)
                            ]
                            detail["decision"] = "review" if added else "inconclusive"
                            detail["reason"] = (
                                "Parcel labels increased: " + ", ".join(added)
                                if added
                                else "Parcel present, but addition not established"
                            )
                            if added:
                                event_id = save_event(
                                    key,
                                    {
                                        "before": before,
                                        "after": after,
                                        "reason": f"Recording parcel candidate ({identity}): {', '.join(added)} — verify before/after",
                                    },
                                )
                                detail["event_id"] = event_id
                                # Evidence and review state must survive an ntfy outage.
                                notify_delivery(cam.get("name", key), added, event_id)
                    state = detail["decision"]
                except Exception as exc:
                    state = "inconclusive"
                    detail = {
                        **detail,
                        "reason": "Analysis unavailable or call limit reached",
                        "error_type": type(exc).__name__,
                    }
                with s.db() as db:
                    db.execute(
                        "UPDATE parcel_jobs SET state=?,detail=? WHERE id=?",
                        (state, json.dumps(detail), identity),
                    )
                s.set_setting(
                    "detector:" + key,
                    {
                        "message": "Last recording: " + state,
                        "updated": time.time(),
                        "recording": identity,
                    },
                )
                self.observed.pop(identity, None)
                return  # Bound work per loop; object detection and timelapses continue.
            status = s.setting("detector:" + key, {})
            if "recording" not in status:
                s.set_setting(
                    "detector:" + key,
                    {
                        "message": "Waiting for a completed recording · parcel review",
                        "updated": time.time(),
                    },
                )
        with s.db() as db:
            total = db.execute("SELECT count(*) FROM parcel_calls").fetchone()[0]
            day = time.strftime("%Y-%m-%d")
            daily = db.execute("SELECT count(*) FROM parcel_calls WHERE day=?", (day,)).fetchone()[
                0
            ]
            monthly = db.execute(
                "SELECT count(*) FROM parcel_calls WHERE day LIKE ?", (day[:7] + "%",)
            ).fetchone()[0]
        s.set_setting(
            "parcel-usage",
            {
                "calls": total,
                "daily": daily,
                "monthly": monthly,
                "trial_limit": int(os.environ.get("PARCEL_TRIAL_CALL_LIMIT", "0")),
                "daily_limit": int(os.environ.get("PARCEL_DAILY_CALL_LIMIT", "20")),
                "monthly_limit": int(os.environ.get("PARCEL_MONTHLY_CALL_LIMIT", "100")),
            },
        )
