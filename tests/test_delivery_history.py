import time

from conftest import paired_admin
from fastapi.testclient import TestClient

from app import storage
from app.main import app


def insert_events(rows):
    with storage.db() as db:
        db.executemany(
            """INSERT INTO events VALUES (?, 'example', ?, 'Parcel', ?, 'before.jpg', 'after.jpg')""",
            rows,
        )


def test_rolling_totals_use_detection_time_and_latest_review(archive):
    now = time.time()
    insert_events(
        [
            ("new", now - 60, "unreviewed"),
            ("older", now - 10 * 86400, "delivery"),
            ("oldest", now - 70 * 86400, "false_alarm"),
            ("expired", now - 91 * 86400, "delivery"),
            ("future", now + 3600, "delivery"),
        ]
    )
    client = paired_admin()

    def history(days):
        return client.get(f"/api/events/history?days={days}").json()

    assert history(7)["counts"] == {"delivery": 0, "false_alarm": 0, "unreviewed": 1}
    assert history(30)["counts"] == {"delivery": 1, "false_alarm": 0, "unreviewed": 1}
    assert history(90)["counts"] == {"delivery": 1, "false_alarm": 1, "unreviewed": 1}
    assert [row["id"] for row in history(30)["items"]] == ["new", "older"]
    for status in ("delivery", "delivery", "false_alarm", "unreviewed"):
        assert client.put("/api/events/new", json={"status": status}).status_code == 200
        counts = history(7)["counts"]
        assert counts[status] == 1 and sum(counts.values()) == 1
    assert client.get("/api/events/history?days=8").status_code == 422
    assert client.get("/api/events/history?page=-1").status_code == 422


def test_totals_cover_all_pages_and_viewers_can_read(archive):
    now = time.time()
    insert_events([(str(i), now - i, "delivery") for i in range(125)])
    admin = paired_admin()
    code = admin.post("/api/pairing-code").json()["code"]
    viewer = TestClient(app, headers={"X-Watchtower": "1"})
    assert viewer.get("/api/events/history").status_code == 401
    assert viewer.post("/api/pair", json={"code": code}).status_code == 200
    result = viewer.get("/api/events/history?page=6").json()
    assert result["counts"]["delivery"] == 125
    assert len(result["items"]) == 5
    assert viewer.put("/api/events/1", json={"status": "false_alarm"}).status_code == 403
