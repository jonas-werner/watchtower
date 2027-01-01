from email.header import decode_header, make_header

import pytest

from app import notifications
from app import storage as s


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def event(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path)
    s.init()
    monkeypatch.setenv("NTFY_INCLUDE_LINK", "1")
    monkeypatch.setenv("NTFY_INCLUDE_IMAGE", "1")
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example")
    monkeypatch.setenv("DELIVERY_NTFY_TOPIC", "private topic")
    monkeypatch.setenv("DELIVERY_WEB_BASE_URL", "http://camera.example:8000/")
    monkeypatch.setenv("NTFY_TOKEN", "secret-token")
    monkeypatch.setenv("DELIVERY_NOTIFY_COOLDOWN", "1800")
    data = b"\xff\xd8\xfftest-image"
    (tmp_path / "after.jpg").write_bytes(data)
    with s.db() as db:
        db.execute(
            "INSERT INTO events(id,camera,created,reason,before_path,after_path) VALUES (?,?,?,?,?,?)",
            ("event123", "front", 1, "Parcel", "before.jpg", "after.jpg"),
        )
    return data


def test_ntfy_attaches_saved_after_image_and_local_link(event, monkeypatch):
    captured = {}

    def send(request, timeout):
        captured.update(
            url=request.full_url,
            body=request.data,
            headers=dict(request.header_items()),
            method=request.method,
            timeout=timeout,
        )
        return Response()

    monkeypatch.setattr(notifications.urllib.request, "urlopen", send)
    assert notifications.notify_delivery("玄関 front door", ["box"], "event123")
    assert captured["url"] == "https://ntfy.example/private%20topic"
    assert captured["body"] == event
    assert captured["method"] == "PUT"
    headers = captured["headers"]
    message = str(make_header(decode_header(headers["Message"])))
    assert message.startswith("Delivery detected at 玄関 front door: box.")
    assert "http://camera.example:8000/api/events/event123/after" in message
    assert headers["Click"] == "http://camera.example:8000/api/events/event123/after"
    assert headers["Content-type"] == "image/jpeg"
    assert headers["Filename"].endswith(".jpg")
    assert headers["Authorization"] == "Bearer secret-token"
    state = s.setting("notifications")
    assert state["configured"] and state["last_error"] is None
    assert state["attachment_error"] is None and state["last_event"] == "event123"
    assert "secret-token" not in str(state) and "private topic" not in str(state)
    assert not notifications.notify_delivery("front door", ["box"], "event123")


def test_ntfy_failure_is_recorded_but_not_raised(event, monkeypatch):
    monkeypatch.setattr(
        notifications.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError()),
    )
    assert not notifications.notify_delivery("front", ["parcel"], "event123")
    assert s.setting("notifications")["last_error"] == "OSError"


def test_missing_attachment_preserves_alert_and_local_link(event, monkeypatch):
    (s.STATE / "after.jpg").unlink()
    requests = []
    monkeypatch.setattr(
        notifications.urllib.request,
        "urlopen",
        lambda request, **kw: (requests.append(request), Response())[1],
    )
    assert notifications.notify_delivery("front", ["parcel"], "event123")
    assert requests[0].method == "POST"
    assert "http://camera.example:8000/api/events/event123/after" in requests[0].data.decode()
    assert s.setting("notifications")["attachment_error"] == "FileNotFoundError"


def test_attachment_works_without_web_base_url(event, monkeypatch):
    monkeypatch.delenv("DELIVERY_WEB_BASE_URL")
    requests = []
    monkeypatch.setattr(
        notifications.urllib.request,
        "urlopen",
        lambda request, **kw: (requests.append(request), Response())[1],
    )
    assert notifications.notify_delivery("front", ["parcel"], "event123")
    assert requests[0].data == event
    assert requests[0].get_header("Click") is None


def test_notification_defaults_to_text_only(event, monkeypatch):
    monkeypatch.delenv("NTFY_INCLUDE_LINK")
    monkeypatch.delenv("NTFY_INCLUDE_IMAGE")
    sent = []
    monkeypatch.setattr(
        notifications.urllib.request, "urlopen", lambda req, **kw: (sent.append(req), Response())[1]
    )
    assert notifications.notify_delivery("Example", ["box"], "event123")
    assert sent[0].method == "POST" and b"camera.example" not in sent[0].data
    assert "Click" not in sent[0].headers and "Filename" not in sent[0].headers
