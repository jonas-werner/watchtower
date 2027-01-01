"""Optional local review worker and independent timelapse capture."""

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timedelta

import cv2
import numpy as np

from . import storage as s
from .objects import Presence, classes_for
from .schedule import capture_window

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")
GO2RTC = os.environ.get("GO2RTC_URL", "http://stream:1984")
scenes = {}
next_capture = {}
model = None
object_presence = {}


def grab(cam, quality="main"):
    # go2rtc shares the camera connection with viewers. No camera credentials here.
    with urllib.request.urlopen(f"{GO2RTC}/api/frame.jpeg?src={cam}_{quality}", timeout=15) as r:
        raw = r.read(12 * 1024 * 1024)
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Frame decode failed")
    return img


def detect_objects(img, classes):
    global model
    if model is None:
        import torch
        from ultralytics import YOLO

        torch.set_num_threads(2)
        path = "/models/yolov8s.pt"
        if not os.path.exists(path):
            raise RuntimeError("Local person model is unavailable")
        model = YOLO(path)
    detections = []
    for result in model.predict(img, imgsz=640, classes=classes, conf=0.45, verbose=False):
        for box in result.boxes:
            cls = int(box.cls[0])
            detections.append(
                {
                    "class": cls,
                    "label": result.names[cls],
                    "confidence": round(float(box.conf[0]), 3),
                    "box": box.xyxyn[0].tolist(),
                }
            )
    return detections


def save_objects(cam, img, detections):
    event_id = uuid.uuid4().hex
    root = s.STATE / "object-events"
    root.mkdir(parents=True, exist_ok=True)
    h, w = img.shape[:2]
    preview = cv2.resize(img, (960, max(1, round(h * 960 / w))))
    ph, pw = preview.shape[:2]
    for d in detections:
        x1, y1, x2, y2 = d["box"]
        a, b = (int(x1 * pw), int(y1 * ph)), (int(x2 * pw), int(y2 * ph))
        cv2.rectangle(preview, a, b, (230, 180, 130), 2)
        cv2.putText(
            preview,
            d["label"],
            (a[0], max(15, a[1] - 5)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (230, 180, 130),
            2,
        )
    path = root / (event_id + ".jpg")
    if not cv2.imwrite(str(path), preview, [cv2.IMWRITE_JPEG_QUALITY, 80]):
        raise OSError("Cannot write detection image")
    with s.db() as c:
        c.execute(
            "INSERT INTO object_events VALUES (?,?,?,?,?)",
            (event_id, cam, time.time(), json.dumps(detections), str(path.relative_to(s.STATE))),
        )


def retain_objects():
    with s.db() as c:
        rows = c.execute(
            "SELECT id,image_path FROM object_events WHERE created<?", (time.time() - 30 * 86400,)
        ).fetchall()
        for row in rows:
            s.safe(s.STATE, row["image_path"]).unlink(missing_ok=True)
            c.execute("DELETE FROM object_events WHERE id=?", (row["id"],))


def save_event(cam, result):
    event_id = uuid.uuid4().hex
    root = s.STATE / "events"
    root.mkdir(parents=True, exist_ok=True)
    paths = []
    for which in ("before", "after"):
        path = root / f"{event_id}-{which}.jpg"
        if not cv2.imwrite(str(path), result[which], [cv2.IMWRITE_JPEG_QUALITY, 85]):
            raise OSError("Cannot write evidence")
        paths.append(str(path.relative_to(s.STATE)))
    with s.db() as c:
        c.execute(
            "INSERT INTO events(id,camera,created,reason,before_path,after_path) VALUES (?,?,?,?,?,?)",
            (event_id, cam, time.time(), result["reason"], *paths),
        )
    return event_id


def timelapse(cam, interval):
    now = time.time()
    if now < next_capture.get(cam, 0):
        return
    next_capture[cam] = now + interval
    # All state, including pending frames, is outside the legacy archive.
    root = s.STATE / "timelapse-frames" / cam / datetime.now().strftime("%Y-%m-%d")
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{int(now)}.jpg"
    frame = grab(cam, "sub")
    if not cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 75]):
        raise OSError("Cannot write timelapse frame")


def stitch_and_retain():
    today = datetime.now().strftime("%Y-%m-%d")
    frames_root = s.STATE / "timelapse-frames"
    if frames_root.exists():
        for day in sorted(frames_root.glob("*/*")):
            if not day.is_dir() or day.name >= today:
                continue
            # At most one daily video per cycle. Source frames survive failed encoding.
            out = s.STATE / "timelapses" / day.parent.name / f"{day.name}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".partial.mp4")
            frames = list(day.glob("*.jpg"))
            if not frames:
                continue
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-y",
                        "-framerate",
                        "15",
                        "-pattern_type",
                        "glob",
                        "-i",
                        str(day / "*.jpg"),
                        "-c:v",
                        "libx264",
                        "-threads",
                        "1",
                        "-pix_fmt",
                        "yuv420p",
                        "-movflags",
                        "+faststart",
                        str(tmp),
                    ],
                    capture_output=True,
                    check=True,
                    timeout=300,
                )
                if tmp.stat().st_size == 0:
                    raise ValueError("Empty video")
                os.replace(tmp, out)
                for f in frames:
                    f.unlink()
                day.rmdir()
            except Exception:
                log.warning("Timelapse encoding failed for %s; source frames retained", day.name)
                tmp.unlink(missing_ok=True)
            break
    # Only new disposable timelapses are aged out. Protected recordings are excluded structurally.
    cutoff = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
    for p in (s.STATE / "timelapses").glob("*/*.mp4"):
        if p.stem < cutoff:
            p.unlink()
    for p in frames_root.glob("*/*"):
        if p.is_dir() and p.name < cutoff:
            shutil.rmtree(p)


def main():
    s.init()
    from .parcel_recordings import RecordingReview

    parcel_review = RecordingReview()
    from .recording_objects import VideoClassifier

    video_classifier = VideoClassifier()
    next_stitch = 0
    while True:
        started = time.time()
        try:
            free = shutil.disk_usage(s.STATE).free
            s.set_setting(
                "worker",
                {
                    "heartbeat": started,
                    "mode": "review only",
                    "cloud_calls": s.setting("parcel-usage", {}).get("calls", 0),
                    "storage_paused": free < 5 * 1024**3,
                },
            )
            for cam in s.config()["cameras"]:
                key = cam["id"]
                settings = s.setting("camera:" + key, {"delivery": False, "timelapse": False})
                if free < 5 * 1024**3:
                    s.set_setting(
                        "detector:" + key,
                        {"message": "Paused: less than 5 GiB free", "updated": time.time()},
                    )
                    continue
                try:
                    img = None
                    detections = []
                    categories = settings.get("object_categories", ["people"])
                    selected = classes_for(categories) if settings.get("object_detection") else []
                    if selected:
                        img = grab(key)
                        detections = detect_objects(img, selected)
                    if settings.get("object_detection"):
                        objects = [d for d in detections if d["class"] in selected]
                        signature = tuple(sorted(categories))
                        if key not in object_presence or object_presence[key][0] != signature:
                            object_presence[key] = (signature, Presence())
                        if object_presence[key][1].update(objects, time.time()):
                            save_objects(key, img, objects)
                        s.set_setting(
                            "objects:" + key,
                            {
                                "message": "Monitoring full image",
                                "updated": time.time(),
                                "detections": objects,
                            },
                        )
                    else:
                        object_presence.pop(key, None)
                        s.set_setting(
                            "objects:" + key, {"message": "Disabled", "updated": time.time()}
                        )
                    if not settings["delivery"]:
                        s.set_setting(
                            "detector:" + key, {"message": "Disabled", "updated": time.time()}
                        )
                except Exception as exc:
                    # Exception strings from media/model libraries can contain connection details.
                    log.warning("Camera %s worker error: %s", key, type(exc).__name__)
                    if settings.get("object_detection"):
                        s.set_setting(
                            "objects:" + key,
                            {
                                "message": "Camera or inference unavailable; retrying",
                                "updated": time.time(),
                            },
                        )
                    s.set_setting(
                        "detector:" + key,
                        {
                            "message": "Camera or inference unavailable; retrying",
                            "updated": time.time(),
                        },
                    )
                if settings["timelapse"] and capture_window(
                    settings.get("timelapse_start", "00:00"), settings.get("timelapse_end", "00:00")
                ):
                    try:
                        timelapse(key, settings.get("interval", 180))
                    except Exception as exc:
                        log.warning("Camera %s timelapse error: %s", key, type(exc).__name__)
                else:
                    next_capture.pop(key, None)
            if free >= 5 * 1024**3:
                parcel_review.poll(save_event)
                if os.path.isfile("/models/yolov8s.pt"):
                    video_classifier.poll(detect_objects)
            if started >= next_stitch:
                retain_objects()
                stitch_and_retain()
                next_stitch = time.time() + 3600
        except Exception:
            log.exception("Worker cycle failed")
        time.sleep(max(1, 5 - (time.time() - started)))


if __name__ == "__main__":
    main()
