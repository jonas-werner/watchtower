import asyncio
import hashlib
import json
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import registry as r
from app import storage as s
from app.main import app


def test_registration_retirement_and_restore_preserve_archive(archive):
    original, rec = archive
    data = original.read_bytes()
    body = r.Registration(
        name="Garage", main_url="rtsp://192.0.2.20/stream1", username="user", password="secret#@"
    )
    camera = r.register(body)
    assert "sources" not in camera
    assert "%23%40" in s.setting("camera-registry")[camera["id"]]["sources"]["main"]
    assert s.setting("camera:" + camera["id"]) is None
    s.set_setting("camera:" + camera["id"], {"delivery": True, "timelapse": True})
    r.set_retired(camera["id"], True)
    assert camera["id"] not in [c["id"] for c in s.config()["cameras"]]
    assert not s.setting("camera:" + camera["id"])["delivery"]
    s.init()
    assert camera["id"] not in [c["id"] for c in s.config()["cameras"]]
    r.set_retired(camera["id"], False)
    assert camera["id"] in [c["id"] for c in s.config()["cameras"]]
    assert not s.setting("camera:" + camera["id"])["timelapse"]
    r.set_retired("samplecam", True)
    assert original.read_bytes() == data
    assert s.recording(rec)["present"]
    assert json.loads(s.CONFIG.read_text())["cameras"][0]["id"] == "samplecam"
    r.set_retired("samplecam", False)
    with pytest.raises(HTTPException):
        r.register(body)


@pytest.mark.parametrize(
    "url",
    [
        "ffmpeg:exec:bad",
        "http://192.0.2.2/",
        "rtsp://user:secret@192.0.2.2/a",
        "rtsp://192.0.2.2/a#video=copy",
        "rtsp://127.0.0.1/x",
        "rtsp://169.254.169.254/x",
        "rtsp://192.0.2.2:invalid/x",
    ],
)
def test_reject_unsafe_stream_syntax(url):
    with pytest.raises(HTTPException):
        r.connection(url)


def test_stream_recovery_and_probe_cleanup(archive, monkeypatch):
    camera = r.register(r.Registration(name="Garage", main_url="rtsp://192.0.2.20/stream1"))
    calls = []

    def handle(request):
        calls.append(request)
        if request.method == "GET" and request.url.path == "/api/streams":
            return httpx.Response(200, json={})
        if request.url.path == "/api/frame.jpeg":
            return httpx.Response(200, content=b"\xff\xd8test")
        return httpx.Response(200)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        r.httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs),
    )
    asyncio.run(r.ensure_streams("http://stream", camera["id"]))
    assert sum(req.method == "PATCH" for req in calls) == 2
    result = asyncio.run(
        r.probe("http://stream", r.Registration(name="Test", main_url="rtsp://192.0.2.20/stream1"))
    )
    assert result["ok"]
    assert sum(req.method == "DELETE" for req in calls) == 2


def test_registry_api_auth_and_no_secret_echo(archive, monkeypatch):
    async def ensure(*args):
        pass

    monkeypatch.setattr(r, "ensure_streams", ensure)
    s.set_setting(
        "pairing",
        {"hash": hashlib.sha256(b"registry-test-code").hexdigest(), "expires": time.time() + 60},
    )
    headers = {"X-Watchtower": "1", "Origin": "http://testserver"}
    with TestClient(app) as client:
        body = {
            "name": "Garage",
            "main_url": "rtsp://192.0.2.20/stream1",
            "password": "secret",
            "username": "user",
        }
        assert client.post("/api/cameras", json=body, headers=headers).status_code == 401
        assert (
            client.post(
                "/api/pair", json={"code": "registry-test-code"}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/cameras",
                json=body,
                headers={"X-Watchtower": "1", "Origin": "http://evil.invalid"},
            ).status_code
            == 403
        )
        result = client.post("/api/cameras", json=body, headers=headers)
        assert result.status_code == 200
        key = result.json()["id"]
        assert "secret" not in client.get("/api/cameras").text
        assert "rtsp://" not in client.get("/api/cameras").text
        invalid = client.post("/api/cameras", json={**body, "name": None}, headers=headers)
        assert invalid.status_code == 422 and "secret" not in invalid.text
        assert client.delete("/api/cameras/" + key, headers=headers).status_code == 200
        assert key in client.get("/api/cameras/retired").text
        assert client.post("/api/cameras/" + key + "/restore", headers=headers).status_code == 200
        assert client.delete("/api/cameras/unknown", headers=headers).status_code == 404


def test_edit_imported_camera_keeps_identity_password_and_features(archive, monkeypatch, tmp_path):
    config = tmp_path / "streams.json"
    config.write_text(
        json.dumps(
            {
                "streams": {
                    "samplecam_main": "rtsp://user:old%23pass@192.0.2.20/main",
                    "samplecam_sub": "rtsp://user:subpass@192.0.2.20/sub",
                }
            }
        )
    )
    monkeypatch.setenv("STREAM_CONFIG_PATH", str(config))
    original_config = s.CONFIG.read_bytes()
    original_streams = config.read_bytes()
    s.set_setting(
        "camera:samplecam",
        {"delivery": True, "timelapse": False, "roi": [0.1, 0.2, 0.3, 0.4], "interval": 180},
    )
    fields = r.editable("samplecam")
    assert fields["has_password"] and "old" not in fields["main_url"]
    fields.pop("has_password")
    fields.pop("id")
    fields.pop("archive_name")
    fields.pop("delivery_capable")
    body = r.CameraEdit(**{**fields, "name": "Entrance", "management_url": "https://192.0.2.20/"})
    r.edit("samplecam", body)
    c = r.entry("samplecam")
    assert c["archive_name"] == "ExampleCam"
    assert c["name"] == "Entrance" and c["management_url"] == "https://192.0.2.20/"
    assert "old%23pass" in c["sources"]["main"] and "subpass" in c["sources"]["sub"]
    assert s.setting("camera:samplecam")["delivery"]
    assert len(s.config()["cameras"]) == 1
    assert s.CONFIG.read_bytes() == original_config and config.read_bytes() == original_streams
    assert archive[0].exists()
    with pytest.raises(HTTPException) as exc:
        r.edit("samplecam", body)
    assert exc.value.status_code == 409
    r.edit(
        "samplecam",
        r.CameraEdit(
            **{**fields, "revision": 1, "password_mode": "replace", "password": "new@secret"}
        ),
    )
    assert "new%40secret" in r.entry("samplecam")["sources"]["main"]
    r.edit("samplecam", r.CameraEdit(**{**fields, "revision": 2, "password_mode": "clear"}))
    assert "new%40secret" not in r.entry("samplecam")["sources"]["main"]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,bad",
        "https://user:secret@camera/",
        "https://camera:bad/",
    ],
)
def test_management_url_rejects_unsafe_links(url):
    with pytest.raises(HTTPException):
        r.management_address(url)


def test_management_url_optional_and_edit_duplicate(archive):
    a = r.register(
        r.Registration(
            name="Garage", main_url="rtsp://192.0.2.20/main", management_url="http://192.0.2.20"
        )
    )
    b = r.register(r.Registration(name="Gate", main_url="rtsp://192.0.2.21/main"))
    assert a["management_url"] == "http://192.0.2.20" and b["management_url"] == ""
    before = s.setting("camera-registry")
    with pytest.raises(HTTPException):
        r.edit(a["id"], r.CameraEdit(name="Gate", main_url="rtsp://192.0.2.20/main"))
    assert before == s.setting("camera-registry")


def test_edit_connection_api_and_downloads(archive, monkeypatch):
    async def ensure(*args):
        pass

    monkeypatch.setattr(r, "ensure_streams", ensure)
    headers = {"X-Watchtower": "1", "Origin": "http://testserver"}
    s.set_setting(
        "pairing",
        {"hash": hashlib.sha256(b"edit-download-code").hexdigest(), "expires": time.time() + 60},
    )
    original, rec_id = archive
    with TestClient(app) as client:
        assert client.get(f"/api/recordings/{rec_id}/video?download=true").status_code == 401
        assert (
            client.post(
                "/api/pair", json={"code": "edit-download-code"}, headers=headers
            ).status_code
            == 200
        )
        body = {
            "name": "Garage",
            "main_url": "rtsp://192.0.2.20/main",
            "username": "user",
            "password": "secret",
        }
        key = client.post("/api/cameras", json=body, headers=headers).json()["id"]
        detail = client.get(f"/api/cameras/{key}/connection")
        assert detail.status_code == 200 and "secret" not in detail.text
        update = {**detail.json(), "name": "Garage west", "management_url": "https://192.0.2.20/"}
        assert (
            client.put(f"/api/cameras/{key}/connection", json=update, headers=headers).status_code
            == 200
        )
        assert r.entry(key)["sources"]["main"] == "rtsp://user:secret@192.0.2.20/main"
        assert client.get("/api/cameras").json()[-1]["management_url"] == "https://192.0.2.20/"
        s.star(rec_id, True)
        expected = original.read_bytes()
        original.unlink()
        response = client.get(f"/api/recordings/{rec_id}/video?download=true")
        assert response.content == expected and response.headers["content-disposition"].startswith(
            "attachment;"
        )
        assert original.name in response.headers["content-disposition"]
        path = s.STATE / "timelapses" / key / "2026-10-10.mp4"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"timelapse")
        r.set_retired(key, True)
        response = client.get(f"/api/timelapses/new/{key}/2026-10-10?download=true")
        assert (
            response.content == b"timelapse"
            and "attachment;" in response.headers["content-disposition"]
        )
        assert client.get(f"/api/timelapses/new/{key}/2026-10-11?download=true").status_code == 404


def test_registered_streams_skip_unchanged_sources_and_recover_on_restart(archive, monkeypatch):
    camera = r.register(r.Registration(name="Example", main_url="rtsp://192.0.2.20/stream1"))
    applied = {}
    writes = []

    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json=applied)
        if request.method == "PATCH":
            name = request.url.params["name"]
            applied[name] = {"producers": [{"url": request.url.params["src"]}]}
            writes.append(name)
        return httpx.Response(200)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        r.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    for _ in range(2):
        asyncio.run(r.ensure_streams("http://stream", camera["id"]))
    assert len(writes) == 2
    applied.clear()
    asyncio.run(r.ensure_streams("http://stream", camera["id"]))
    assert len(writes) == 4
