import hashlib

import pytest
from fastapi.testclient import TestClient

from app import storage as s
from app.main import app


def test_star_survives_original_retention_and_restart(archive):
    original, rec_id = archive
    expected = original.read_bytes()
    result = s.star(rec_id, True)
    assert result["starred"] == 1 and result["digest"] == hashlib.sha256(expected).hexdigest()
    assert original.read_bytes() == expected
    original.unlink()  # Simulate the old service expiring the original.
    s.init()
    s.scan()
    assert s.media(rec_id).read_bytes() == expected
    s.star(rec_id, False)
    assert s.media(rec_id).read_bytes() == expected


def test_failed_copy_is_not_starred(archive, monkeypatch):
    original, rec_id = archive
    monkeypatch.setattr(s, "hash_file", lambda p: "bad digest")
    with pytest.raises(ValueError):
        s.star(rec_id, True)
    assert s.recording(rec_id)["starred"] == 0
    assert s.recording(rec_id)["preserved"] is None
    assert original.exists()
    assert not list((s.STATE / "protected").glob("*.partial"))


def test_star_handles_expired_source(archive):
    original, rec_id = archive
    original.unlink()
    with pytest.raises(FileNotFoundError):
        s.star(rec_id, True)
    assert not s.recording(rec_id)["starred"]


def test_restar_checks_existing_copy(archive):
    _, rec_id = archive
    s.star(rec_id, True)
    s.star(rec_id, False)
    s.media(rec_id).write_bytes(b"corruption")
    with pytest.raises(ValueError):
        s.star(rec_id, True)
    assert not s.recording(rec_id)["starred"]


def test_paths_cannot_escape(archive, tmp_path):
    with pytest.raises(ValueError):
        s.safe(s.LEGACY, "../outside")
    link = s.LEGACY / "outside"
    link.symlink_to(tmp_path)
    with pytest.raises(ValueError):
        s.safe(s.LEGACY, "outside/config.json")


def test_auth_origin_pairing_and_media_range(archive):
    original, rec_id = archive
    import time

    s.set_setting(
        "pairing",
        {"hash": hashlib.sha256(b"test-pairing-code").hexdigest(), "expires": time.time() + 60},
    )
    with TestClient(app) as client:
        assert client.get("/api/recordings").status_code == 401
        assert client.post("/api/pair", json={"code": "test-pairing-code"}).status_code == 403
        headers = {"X-Watchtower": "1", "Origin": "http://testserver"}
        assert (
            client.post(
                "/api/pair", json={"code": "test-pairing-code"}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/pair", json={"code": "test-pairing-code"}, headers=headers
            ).status_code
            == 401
        )
        listing = client.get("/api/recordings").json()
        assert listing["total"] == 1
        assert (
            client.put(
                f"/api/recordings/{rec_id}/star",
                json={"enabled": True},
                headers={"X-Watchtower": "1", "Origin": "http://evil.invalid"},
            ).status_code
            == 403
        )
        assert (
            client.put(
                f"/api/recordings/{rec_id}/star", json={"enabled": True}, headers=headers
            ).status_code
            == 200
        )
        assert client.get(f"/api/recordings/{rec_id}").json()["starred"] is True
        assert (
            client.put(
                f"/api/recordings/{rec_id}/star", json={"enabled": False}, headers=headers
            ).status_code
            == 200
        )
        assert client.get(f"/api/recordings/{rec_id}").json() == {
            "id": rec_id,
            "starred": False,
            "protected": False,
        }
        schedule = {
            "delivery": False,
            "timelapse": False,
            "roi": [0.1, 0.1, 0.5, 0.5],
            "interval": 180,
            "timelapse_start": "18:00",
            "timelapse_end": "06:00",
        }
        assert (
            client.put(
                "/api/cameras/samplecam/settings", json=schedule, headers=headers
            ).status_code
            == 200
        )
        assert client.get("/api/cameras").json()[0]["settings"]["timelapse_end"] == "06:00"
        assert (
            client.put(
                "/api/cameras/samplecam/settings",
                json={**schedule, "delivery": True},
                headers=headers,
            ).status_code
            == 409
        )
        s.set_setting(
            "rekognition-credentials",
            {"access_key_id": "A" * 20, "secret_access_key": "b" * 40, "region": "us-east-1"},
        )
        assert (
            client.put(
                "/api/cameras/samplecam/settings",
                json={**schedule, "delivery": True},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post("/api/cameras/samplecam/reset-reference", headers=headers).status_code
            == 200
        )
        response = client.get(f"/api/recordings/{rec_id}/video", headers={"Range": "bytes=0-8"})
        assert response.status_code == 206 and response.content == original.read_bytes()[:9]
        assert (
            client.put(
                "/api/cameras/samplecam/settings",
                json={
                    "delivery": True,
                    "timelapse": False,
                    "roi": [0.9, 0.9, 0.3, 0.3],
                    "interval": 180,
                },
                headers=headers,
            ).status_code
            == 422
        )
        assert client.get("/api/recordings/unknown/video").status_code == 404
        assert client.post("/api/logout", headers=headers).status_code == 200
        assert client.get("/api/overview").status_code == 401


def test_delivery_review_persists_both_outcomes(archive):
    from app.main import Review, events, review_event

    with s.db() as db:
        db.execute(
            "INSERT INTO events VALUES ('trial','samplecam',0,'test','unreviewed','before.jpg','after.jpg')"
        )
    for status in ("false_alarm", "delivery", "unreviewed"):
        assert review_event("trial", Review(status=status)) == {"ok": True}
        assert next(e for e in events() if e["id"] == "trial")["status"] == status


def test_pairing_always_required(archive, monkeypatch):
    monkeypatch.setenv("PAIRING_REQUIRED", "false")
    assert TestClient(app).get("/api/cameras").status_code == 401


def test_unstar_releases_duplicate_after_grace(archive):
    original, rec_id = archive
    s.star(rec_id, True)
    s.star(rec_id, False)
    r = s.recording(rec_id)
    copy = s.safe(s.STATE, r["preserved"])
    s.release_expired_copies(r["released_at"] + 86399)
    assert copy.exists()
    s.release_expired_copies(r["released_at"] + 86401)
    assert not copy.exists() and original.exists()
    assert s.media(rec_id) == original


def test_unstar_expired_original_and_restar_protection(archive):
    original, rec_id = archive
    s.star(rec_id, True)
    s.star(rec_id, False)
    r = s.recording(rec_id)
    copy = s.safe(s.STATE, r["preserved"])
    original.unlink()
    with s.db() as db:
        db.execute("UPDATE recordings SET captured='2020-01-01T00:00:00' WHERE id=?", (rec_id,))
    s.star(rec_id, True)
    s.release_expired_copies(r["released_at"] + 86401)
    assert copy.exists()
    s.star(rec_id, False)
    r = s.recording(rec_id)
    s.release_expired_copies(r["released_at"] + 86401)
    assert not copy.exists() and not s.recording(rec_id)["present"]


def test_released_recent_recording_keeps_seven_day_floor(archive):
    from datetime import datetime

    original, rec_id = archive
    s.star(rec_id, True)
    s.star(rec_id, False)
    original.unlink()
    r = s.recording(rec_id)
    with s.db() as db:
        db.execute(
            "UPDATE recordings SET captured=? WHERE id=?",
            (datetime.fromtimestamp(r["released_at"]).isoformat(), rec_id),
        )
    s.release_expired_copies(r["released_at"] + 86401)
    assert s.media(rec_id).exists()


def test_missing_thumbnail_generated_cached_without_changing_video(archive, monkeypatch):
    import io
    from types import SimpleNamespace

    from PIL import Image

    from app import main

    original, rec_id = archive
    content = original.read_bytes()
    image = io.BytesIO()
    Image.new("RGB", (640, 360), "blue").save(image, "JPEG")
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=image.getvalue())

    monkeypatch.setattr(main.subprocess, "run", run)
    first = main.thumbnail(rec_id)
    assert first.media_type == "image/jpeg"
    assert main.generated_thumbnail(rec_id).is_file()
    main.thumbnail(rec_id)
    assert len(calls) == 1
    assert original.read_bytes() == content


def test_failed_preview_extraction_does_not_cache_bad_file(archive, monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app import main

    original, rec_id = archive
    monkeypatch.setattr(main.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=b""))
    with pytest.raises(HTTPException) as error:
        main.thumbnail(rec_id)
    assert error.value.status_code == 404
    assert not list((s.STATE / "thumbnail-cache").iterdir())
    assert original.exists()
