import hashlib
import time

import numpy as np
from fastapi.testclient import TestClient

from app import detector
from app import storage as s
from app.main import app
from app.objects import Presence, classes_for


def test_categories_and_presence_suppression():
    assert classes_for(["people"]) == [0]
    assert 0 not in classes_for(["vehicles", "animals"])
    assert set(classes_for(["people", "vehicles"])) == {0, 1, 2, 3, 5, 7}
    p = Presence()
    person = [{"label": "person"}]
    assert p.update(person, 100)
    assert not p.update(person, 1000)
    assert not p.update([], 1010)
    assert not p.update(person, 1020)
    assert not p.update([], 1051)
    assert p.update(person, 1081)


def test_full_frame_inference_and_event_storage(archive, monkeypatch):
    class Box:
        cls = [0]
        conf = [0.9]
        xyxyn = np.array([[0.01, 0.01, 0.2, 0.3]])

    class Result:
        boxes = [Box()]
        names = {0: "person"}

    class Model:
        def predict(self, img, **kwargs):
            assert img.shape == (480, 640, 3)
            assert kwargs["classes"] == [0, 2]
            return [Result()]

    monkeypatch.setattr(detector, "model", Model())
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    detections = detector.detect_objects(img, [0, 2])
    assert detections[0]["box"] == [0.01, 0.01, 0.2, 0.3]
    detector.save_objects("samplecam", img, detections)
    with s.db() as c:
        row = c.execute("SELECT * FROM object_events").fetchone()
        assert (s.STATE / row["image_path"]).is_file()
        c.execute("UPDATE object_events SET created=?", (time.time() - 31 * 86400,))
    detector.retain_objects()
    assert not (s.STATE / row["image_path"]).exists()
    assert archive[0].exists()


def test_independent_settings_and_authenticated_events(archive):
    s.set_setting(
        "pairing",
        {"hash": hashlib.sha256(b"object-test-code").hexdigest(), "expires": time.time() + 60},
    )
    headers = {"X-Watchtower": "1", "Origin": "http://testserver"}
    with TestClient(app) as client:
        assert client.get("/api/object-events").status_code == 401
        assert (
            client.post("/api/pair", json={"code": "object-test-code"}, headers=headers).status_code
            == 200
        )
        settings = client.get("/api/cameras").json()[0]["settings"]
        assert not settings["object_detection"]
        settings.update(
            object_detection=True, object_categories=["vehicles", "animals"], delivery=False
        )
        assert (
            client.put(
                "/api/cameras/samplecam/settings", json=settings, headers=headers
            ).status_code
            == 200
        )
        saved = client.get("/api/cameras").json()[0]["settings"]
        assert saved["object_detection"] and not saved["delivery"]
        assert saved["object_categories"] == ["vehicles", "animals"]
        assert (
            client.put(
                "/api/cameras/samplecam/settings",
                json={**settings, "object_categories": []},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.put(
                "/api/cameras/samplecam/settings",
                json={**settings, "object_categories": ["invalid"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert client.get("/api/object-events").json() == []
