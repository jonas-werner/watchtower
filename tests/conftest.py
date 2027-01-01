import hashlib
import time

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import storage
from app.main import app, attempts


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    key = tmp_path / "credentials.key"
    key.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("WATCHTOWER_KEY_FILE", str(key))
    attempts.clear()


def paired_admin():
    client = TestClient(app, headers={"X-Watchtower": "1"})
    storage.set_setting(
        "pairing",
        {
            "hash": hashlib.sha256(b"initial-code").hexdigest(),
            "expires": time.time() + 60,
            "role": "admin",
        },
    )
    assert client.post("/api/pair", json={"code": "initial-code"}).status_code == 200
    return client


@pytest.fixture
def archive(tmp_path, monkeypatch):
    import json

    from app import storage as s

    monkeypatch.setattr(s, "STATE", tmp_path / "new")
    monkeypatch.setattr(s, "LEGACY", tmp_path / "legacy")
    monkeypatch.setattr(s, "CONFIG", tmp_path / "config.json")
    s.CONFIG.write_text(
        json.dumps(
            {
                "cameras": [
                    {
                        "id": "samplecam",
                        "name": "Sample camera",
                        "archive_name": "ExampleCam",
                        "delivery_capable": False,
                    }
                ]
            }
        )
    )
    p = s.LEGACY / "recordings/ExampleCam/2026/10/10/ExampleCam-2026-10-10-12-00-00.mp4"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"important footage" * 1000)
    s.init()
    s.scan()
    with s.db() as c:
        rec_id = c.execute("SELECT id FROM recordings").fetchone()[0]
    return p, rec_id
