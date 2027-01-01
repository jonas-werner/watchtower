import json
import os
from pathlib import Path

import pytest
from conftest import paired_admin
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient

from app import storage as s
from app.main import app
from app.maintenance import backup_metadata
from scripts.check_restore import verify
from scripts.recover_admin import recover


def pair(code):
    client = TestClient(app, headers={"X-Watchtower": "1"})
    assert client.post("/api/pair", json={"code": code}).status_code == 200
    return client


def test_roles_and_local_recovery(archive):
    admin = paired_admin()
    assert admin.get("/api/overview").json()["role"] == "admin"
    viewer = pair(admin.post("/api/pairing-code").json()["code"])
    assert viewer.get("/api/overview").json()["role"] == "viewer"
    assert viewer.get("/api/recordings").status_code == 200
    assert "management_url" not in viewer.get("/api/cameras").json()[0]
    for path in ("cameras/samplecam/connection", "settings/rekognition", "delivery-jobs"):
        assert viewer.get("/api/" + path).status_code == 403
    assert viewer.post("/api/pairing-code").status_code == 403
    assert (
        viewer.put("/api/recordings/" + archive[1] + "/star", json={"enabled": True}).status_code
        == 403
    )
    other = pair(admin.post("/api/pairing-code?role=admin").json()["code"])
    assert other.get("/api/overview").json()["role"] == "admin"
    recovery = recover(s.STATE / "watchtower.db")
    for client in (admin, viewer, other):
        assert client.get("/api/cameras").status_code == 401
    assert pair(recovery).get("/api/overview").json()["role"] == "admin"


def test_credential_migration_and_restore(archive):
    sample = {"value": "fixture-only-marker"}
    with s.db() as db:
        db.execute("INSERT INTO settings VALUES (?,?)", ("camera-registry", json.dumps(sample)))
    s.init()
    s.set_setting("rekognition-credentials", sample)
    with s.db() as db:
        for key in s.PRIVATE_SETTINGS:
            raw = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()[0]
            assert raw.startswith("fernet:") and sample["value"] not in raw
            assert s.setting(key) == sample
    s.star(archive[1], True)
    backup = Path(backup_metadata(s.STATE / "backups"))
    assert not (backup / "credentials.key").exists()
    assert verify(backup, s.STATE) == 1
    key = Path(os.environ["WATCHTOWER_KEY_FILE"])
    original = key.read_bytes()
    key.write_bytes(Fernet.generate_key())
    with pytest.raises(InvalidToken):
        verify(backup, s.STATE)
    key.write_bytes(original)
    (s.STATE / s.recording(archive[1])["preserved"]).write_bytes(b"incomplete")
    with pytest.raises(ValueError):
        verify(backup, s.STATE)


def test_prepare_upgrade_keeps_key_and_rejects_a_lost_key(tmp_path, monkeypatch):
    from scripts.prepare_upgrade import prepare

    monkeypatch.setattr(s, "STATE", tmp_path / "state")
    s.init()
    key = tmp_path / "credentials.key"
    key.unlink()
    prepare(tmp_path)
    first = key.read_bytes()
    s.set_setting("camera-registry", {})
    prepare(tmp_path)
    assert key.read_bytes() == first
    key.unlink()
    with pytest.raises(RuntimeError):
        prepare(tmp_path)
    assert not key.exists()


def test_backup_excludes_pairing_and_imported_secrets(archive):
    admin = paired_admin()
    admin.post("/api/pairing-code")
    config = json.loads(s.CONFIG.read_text())
    config["cameras"][0]["sources"] = {"main": "sensitive-fixture"}
    s.CONFIG.write_text(json.dumps(config))
    backup = Path(backup_metadata(s.STATE / "backups"))
    assert "sensitive-fixture" not in (backup / "config.json").read_text()
    import sqlite3

    with sqlite3.connect(backup / "watchtower.db") as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM settings WHERE key='pairing'").fetchone()[0] == 0
