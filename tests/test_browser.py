"""Optional Playwright checks with local static assets and synthetic camera data."""

import shutil
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
STATIC = Path(__file__).parents[1] / "app/static"


@pytest.mark.parametrize("role", ["viewer", "admin"])
def test_live_and_access_controls(role):
    payload = {
        "/api/cameras": [{"id": "example", "name": "Example", "settings": {}}],
        "/api/overview": {
            "role": role,
            "counts": {},
            "disk": {"total": 1000, "used": 100, "free": 900, "used_percent": 10},
            "starred": 0,
            "worker": {},
            "pairing_required": True,
        },
        "/api/recordings": {"items": [], "total": 0},
    }

    def respond(route):
        path = route.request.url.split("?")[0].removeprefix("http://watchtower.test")
        if path in payload:
            route.fulfill(json=payload[path])
        elif path == "/":
            route.fulfill(path=STATIC / "index.html")
        elif path.startswith("/static/"):
            route.fulfill(path=STATIC / path.removeprefix("/static/"))
        else:
            route.fulfill(status=404)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.route("**/*", respond)
        page.route_web_socket("**/*", lambda ws: None)
        page.goto("http://watchtower.test/")
        page.locator("[data-live]").click()
        assert page.locator(".camera-card video").evaluate("v => v.muted")
        assert page.locator(".camera-card camera-player").evaluate("p => p.media") == "video"
        player = page.locator("#player-dialog camera-player")
        assert player.evaluate("p => p.media") == "video,audio"
        assert not player.locator("video").evaluate("v => v.muted")
        for failure, expected in [("AbortError", False), ("NotAllowedError", True)]:
            player.evaluate(
                """(p, name) => {
                p.video.play = () => p.video.muted ? Promise.resolve() : Promise.reject(new DOMException('',name));
                p.play();
            }""",
                failure,
            )
            assert player.locator("video").evaluate("v => v.muted") is expected
        page.locator("#close-player").click()
        assert player.count() == 0
        assert page.locator('[data-page="settings"]').is_visible() == (role == "admin")
        if role == "admin":
            page.locator('[data-page="storage"]').click()
            assert page.locator("#pair-role").input_value() == "viewer"
        browser.close()


def test_delivery_review_summary_and_periods():
    status = "unreviewed"

    def respond(route):
        nonlocal status
        req = route.request
        path = req.url.removeprefix("http://watchtower.test")
        if path == "/":
            return route.fulfill(path=STATIC / "index.html")
        if path.startswith("/static/"):
            return route.fulfill(path=STATIC / path.removeprefix("/static/"))
        if path == "/api/overview":
            return route.fulfill(json={"role": "admin", "starred": 0})
        if path in ("/api/cameras",) or path.startswith("/api/delivery-jobs"):
            return route.fulfill(json=[])
        if path.startswith("/api/events/history"):
            active = "days=7&" not in path
            items = (
                [
                    {
                        "id": "one",
                        "created": 100,
                        "reason": "Parcel",
                        "camera": "example",
                        "status": status,
                    }
                ]
                if active
                else []
            )
            counts = {
                outcome: int(active and outcome == status)
                for outcome in ("delivery", "false_alarm", "unreviewed")
            }
            return route.fulfill(json={"counts": counts, "page_size": 20, "items": items})
        if req.method == "PUT" and path == "/api/events/one":
            status = req.post_data_json["status"]
            return route.fulfill(json={"ok": True})
        route.fulfill(status=404)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/*", respond)
        page.goto("http://watchtower.test/#deliveries")
        values = page.locator(".delivery-summary .stat-value")
        playwright.expect(values).to_have_text(["0", "0", "1", "—"])
        for action, expected in [
            ("delivery", ["1", "0", "0", "100%"]),
            ("false_alarm", ["0", "1", "0", "0%"]),
            ("unreviewed", ["0", "0", "1", "—"]),
        ]:
            page.locator('[data-status="' + action + '"]').click()
            playwright.expect(values).to_have_text(expected)
        page.get_by_role("button", name="7 days", exact=True).click()
        playwright.expect(values).to_have_text(["0", "0", "0", "—"])
        page.get_by_role("button", name="90 days", exact=True).click()
        playwright.expect(values).to_have_text(["0", "0", "1", "—"])
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        browser.close()
