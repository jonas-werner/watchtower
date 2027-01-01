import numpy as np
import pytest

from app import storage as s
from app.parcel_recordings import RecordingReview, compare, counts, reserve_call


def frames(parcel=False, offset=0):
    img = np.full((240, 320, 3), 110, dtype=np.uint8)
    img[180:183, :] = 75
    if parcel:
        img[100:170, 130:200] = 200
    return [np.clip(img.astype(int) + offset, 0, 255).astype("uint8") for _ in range(3)]


def test_persistent_parcel_passes_local_gate():
    assert compare(frames(), frames(True))["decision"] == "candidate"


def test_brightness_and_unchanged_parcel_skip_aws():
    assert compare(frames(True), frames(True, 35))["decision"] == "unchanged"


def test_single_obstruction_is_ignored_when_other_frames_agree():
    end = frames()
    end[1][40:210, 40:280] = 230
    assert compare(frames(), end)["decision"] == "unchanged"


def test_label_filter_and_counts():
    assert counts(
        {
            "Labels": [
                {"Name": "Person", "Confidence": 99},
                {"Name": "Box", "Confidence": 90, "Instances": [{}, {}]},
                {"Name": "Envelope", "Confidence": 50},
            ]
        }
    ) == {"box": 2}


def test_persistent_call_budget_and_crash_handling(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path)
    s.init()
    monkeypatch.setenv("PARCEL_TRIAL_CALL_LIMIT", "2")
    RecordingReview()
    reserve_call()
    reserve_call()
    with pytest.raises(RuntimeError):
        reserve_call()
    with s.db() as db:
        db.execute("INSERT INTO parcel_jobs VALUES ('job','camera','x','processing','{}',0)")
    RecordingReview()
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM parcel_calls").fetchone()[0] == 2
        assert db.execute("SELECT state FROM parcel_jobs").fetchone()[0] == "inconclusive"


def test_default_zero_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path)
    s.init()
    monkeypatch.delenv("PARCEL_TRIAL_CALL_LIMIT", raising=False)
    RecordingReview()
    with pytest.raises(RuntimeError):
        reserve_call()


def test_recording_processed_once_and_only_after_stable_upload(tmp_path, monkeypatch):
    import os
    import time

    from app import parcel_recordings as p

    monkeypatch.setattr(s, "STATE", tmp_path / "state")
    monkeypatch.setattr(s, "LEGACY", tmp_path / "legacy")
    s.init()
    monkeypatch.setattr(
        s, "config", lambda **kwargs: {"cameras": [{"id": "front", "archive_name": "Front"}]}
    )
    s.set_setting("camera:front", {"delivery": True, "roi": [0, 0, 1, 1]})
    s.set_setting("parcel-recordings-start", 1)
    s.set_setting(
        "rekognition-credentials",
        {"access_key_id": "A" * 20, "secret_access_key": "b" * 40, "region": "us-east-1"},
    )
    path = s.LEGACY / "recordings/Front/2026/10/10/test.mp4"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"video")
    os.utime(path, (time.time() - 60, time.time() - 60))
    s.scan()
    before_context = frames()[0]
    after_context = frames(True)[0]
    monkeypatch.setattr(
        p,
        "samples",
        lambda *args, **kwargs: (frames(), frames(True), [before_context] * 3, [after_context] * 3),
    )
    calls = []

    def recognize(img):
        assert img is (after_context if not calls else before_context)
        calls.append(1)
        return (
            {"Labels": [{"Name": "Box", "Confidence": 95}]} if len(calls) == 1 else {"Labels": []}
        )

    monkeypatch.setattr(p, "recognize", recognize)
    notifications = []
    monkeypatch.setattr(p, "notify_delivery", lambda *args: notifications.append(args))
    review = RecordingReview()
    events = []

    def save(*args):
        events.append(args)
        return "saved-event"

    review.poll(save)
    assert not calls
    for key, (signature, _) in review.observed.items():
        review.observed[key] = (signature, time.time() - 31)
    review.next_poll = 0
    review.poll(save)
    assert len(calls) == 2 and len(events) == 1
    assert events[0][1]["before"] is before_context
    assert events[0][1]["after"] is after_context
    assert notifications == [("front", ["box"], "saved-event")]
    review.next_poll = 0
    review.poll(lambda *x: events.append(x))
    assert len(calls) == 2
    with s.db() as db:
        assert db.execute("SELECT state FROM parcel_jobs").fetchone()[0] == "review"


def test_recognition_crop_expands_zone_and_clips_to_frame():
    from app.parcel_recordings import recognition_roi

    assert recognition_roi([0.39, 0.71, 0.18, 0.24]) == pytest.approx([0.30, 0.59, 0.36, 0.41])
    assert recognition_roi([0, 0, 1, 1]) == [0, 0, 1, 1]


def test_samples_keep_zone_gate_and_context_views_aligned(monkeypatch):
    import cv2

    from app import parcel_recordings as p

    image = np.zeros((100, 200, 3), dtype=np.uint8)
    image[:, :100] = 80
    image[:, 100:] = 180
    encoded = cv2.imencode(".jpg", image)[1].tobytes()

    def output(command, **kwargs):
        return b'{"format":{"duration":20}}' if command[0] == "ffprobe" else encoded

    monkeypatch.setattr(p.subprocess, "check_output", output)
    starts, ends, context_starts, context_ends = p.samples(
        "video", [0.4, 0.4, 0.2, 0.2], context=True
    )
    assert len(starts) == len(ends) == len(context_starts) == len(context_ends) == 3
    assert starts[0].shape == (20, 40, 3)
    assert context_starts[0].shape == (40, 80, 3)
    assert np.array_equal(starts[0], context_starts[0][10:30, 20:60])


def test_no_agreeing_endpoint_frames_is_inconclusive():
    end = frames()
    end[0][20:160, 20:140] = 230
    end[1][50:210, 150:300] = 230
    end[2][130:230, 40:250] = 230
    assert compare(frames(), end)["decision"] == "inconclusive"


def test_parcel_with_one_door_obstruction_passes():
    start = frames()
    start[2][40:210, 40:280] = 230
    assert compare(start, frames(True))["decision"] == "candidate"


def test_production_monthly_budget_survives_daily_reset(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path)
    s.init()
    monkeypatch.setenv("PARCEL_TRIAL_CALL_LIMIT", "-1")
    monkeypatch.setenv("PARCEL_MONTHLY_CALL_LIMIT", "2")
    RecordingReview()
    reserve_call()
    reserve_call()
    with pytest.raises(RuntimeError):
        reserve_call()
