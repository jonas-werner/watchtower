import json

import pytest

from app import rekognition_settings as aws
from app import storage as s


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "STATE", tmp_path / "state")
    monkeypatch.setattr(s, "CONFIG", tmp_path / "config.json")
    s.CONFIG.write_text(
        json.dumps({"cameras": [{"id": "front", "name": "Sample camera", "archive_name": "Front"}]})
    )
    s.init()
    from conftest import paired_admin

    return paired_admin()


def test_registration_gate_redaction_and_removal(client):
    headers = {"X-Watchtower": "1"}
    camera = {"delivery": True, "timelapse": False, "roi": [0, 0, 1, 1], "interval": 180}
    assert (
        client.put("/api/cameras/front/settings", json=camera, headers=headers).status_code == 409
    )
    secret = {"access_key_id": "A" * 20, "secret_access_key": "b" * 40, "region": "us-east-1"}
    result = client.put("/api/settings/rekognition", json=secret, headers=headers)
    assert result.status_code == 200 and result.json()["registered"]
    for url in ["/api/settings/rekognition", "/api/overview"]:
        response = client.get(url)
        assert secret["secret_access_key"] not in response.text
        assert secret["access_key_id"] not in response.text
    assert (
        client.put("/api/cameras/front/settings", json=camera, headers=headers).status_code == 200
    )
    assert client.delete("/api/settings/rekognition", headers=headers).status_code == 200
    assert not s.setting("camera:front")["delivery"]
    assert not aws.status()["registered"]
    with s.db() as db:
        audit = str([tuple(r) for r in db.execute("SELECT * FROM audit")])
    assert secret["secret_access_key"] not in audit


def test_legacy_import_never_overwrites_registration_or_removal(client, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "A" * 20)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "b" * 40)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    aws.import_environment()
    assert aws.status()["registered"]
    s.set_setting(aws.KEY, {})
    aws.import_environment()
    assert not aws.status()["registered"]


def test_invalid_credentials_are_not_echoed(client):
    result = client.put(
        "/api/settings/rekognition",
        headers={"X-Watchtower": "1"},
        json={"access_key_id": "bad", "secret_access_key": "private-secret", "region": "invalid"},
    )
    assert result.status_code == 422
    assert "private-secret" not in result.text
