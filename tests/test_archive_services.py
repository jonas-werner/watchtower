from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from services.ingest import main as ingest
from services.retention import main as retention


def test_interrupted_transfer_and_duplicate_name(tmp_path, monkeypatch):
    source = tmp_path / "upload.mp4"
    source.write_bytes(b"complete upload")
    destination = tmp_path / "archive" / "clip.mp4"

    def fail(incoming, output, **kwargs):
        output.write(b"partial")
        raise OSError("Interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(ingest.shutil, "copyfileobj", fail)
        with pytest.raises(OSError):
            ingest.publish(source, destination)
    assert source.exists() and not list(destination.parent.iterdir())
    destination.write_bytes(b"original")
    saved = ingest.publish(source, destination)
    assert saved.name == "clip_1.mp4"
    assert saved.read_bytes() == b"complete upload"
    assert destination.read_bytes() == b"original"
    assert not source.exists()


def test_retention_preview_and_recent_history(tmp_path, monkeypatch):
    def recording(age):
        path = (
            tmp_path
            / "recordings"
            / "Example"
            / (date.today() - timedelta(days=age)).strftime("%Y/%m/%d")
            / "clip.mp4"
        )
        path.parent.mkdir(parents=True)
        path.write_bytes(b"recording")
        return path

    old, recent = recording(30), recording(1)
    monkeypatch.setattr(
        retention.shutil, "disk_usage", lambda _: SimpleNamespace(total=100, free=2)
    )
    assert retention.enforce_disk_space(tmp_path, 10, 7, True)
    assert recent.exists() and old.exists()
    assert retention.enforce_disk_space(tmp_path, 10, 7, False)
    assert recent.exists() and not old.exists()
