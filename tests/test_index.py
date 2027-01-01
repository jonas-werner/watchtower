import json
import os

from app import storage as s
from app.main import object_events


def test_incremental_add_remove_and_full_reconciliation(archive):
    path, identity = archive
    os.utime(path, (1, 1))
    index = s.ArchiveIndex()
    index.refresh()
    index.refresh()
    assert s.recording(identity)["present"]
    late = path.with_name("late.mp4")
    late.write_bytes(b"late arrival")
    index.refresh()
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM recordings WHERE present").fetchone()[0] == 2
    path.unlink()
    index.refresh()
    assert not s.recording(identity)["present"]
    late.write_bytes(b"replaced in place")
    index.next_full = 0
    index.refresh()
    with s.db() as db:
        assert (
            db.execute("SELECT bytes FROM recordings WHERE present").fetchone()[0]
            == late.stat().st_size
        )
    late.unlink()
    late.parent.rmdir()
    index.refresh()
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM recordings WHERE present").fetchone()[0] == 0


def test_filter_before_result_limit(archive):
    with s.db() as db:
        db.executemany(
            "INSERT INTO object_events VALUES (?,?,?,?,?)",
            [
                (str(i), "example", i, json.dumps([{"class": 16 if i < 2 else 0}]), "unused")
                for i in range(150)
            ],
        )
    assert len(object_events()) == 100
    assert [event["id"] for event in object_events("animals")] == ["1", "0"]
