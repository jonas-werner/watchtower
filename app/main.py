import asyncio
import hashlib
import io
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Literal

import httpx
import websockets
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from . import registry
from . import rekognition_settings as rekognition
from . import storage as s

GO2RTC = os.environ.get("GO2RTC_URL", "http://127.0.0.1:1984")
STATIC = Path(__file__).parent / "static"
log = logging.getLogger("watchtower")
attempts = defaultdict(deque)
thumbnail_slots = threading.BoundedSemaphore(2)


async def background():
    index = s.ArchiveIndex()
    next_cleanup = 0
    while True:
        try:
            await asyncio.to_thread(index.refresh)
            if time.monotonic() >= next_cleanup:
                await asyncio.to_thread(s.release_expired_copies)
                await asyncio.to_thread(prune_thumbnail_cache)
                next_cleanup = time.monotonic() + 120
        except Exception:
            log.exception("Archive indexing failed")
        await asyncio.sleep(30)


async def stream_registry():
    while True:
        for c in s.config()["cameras"]:
            try:
                await registry.ensure_streams(GO2RTC, c["id"])
            except Exception:
                log.warning("Registered camera stream unavailable: %s", c["id"])
        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app):
    s.init()
    task = asyncio.create_task(background())
    streams = asyncio.create_task(stream_registry())
    yield
    task.cancel()
    streams.cancel()
    await asyncio.gather(task, streams, return_exceptions=True)


app = FastAPI(
    title="Watchtower", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Never echo credential-bearing registration inputs in validation responses.
    return JSONResponse(
        {"detail": "Invalid request fields. Check the values and try again."}, status_code=422
    )


@app.post("/api/cameras/test")
async def test_camera(body: registry.Registration):
    return await registry.probe(GO2RTC, body)


@app.post("/api/cameras")
async def register_camera(body: registry.Registration):
    result = registry.register(body)
    try:
        await registry.ensure_streams(GO2RTC, result["id"])
    except Exception:
        pass  # Stored inventory survives a temporarily unavailable stream service.
    return result


@app.get("/api/cameras/retired")
def retired_cameras():
    retired = set(s.setting("retired-cameras", []))
    return [
        registry.public(c) for c in s.config(include_retired=True)["cameras"] if c["id"] in retired
    ]


@app.get("/api/cameras/{cam}/connection")
def camera_connection(cam: str):
    return registry.editable(cam)


@app.post("/api/cameras/{cam}/test")
async def test_existing_camera(cam: str, body: registry.CameraEdit):
    return await registry.probe_sources(GO2RTC, registry.edited_sources(registry.entry(cam), body))


@app.put("/api/cameras/{cam}/connection")
async def edit_camera(cam: str, body: registry.CameraEdit):
    result = registry.edit(cam, body)
    try:
        await registry.ensure_streams(GO2RTC, cam)
        result["stream_pending"] = False
    except Exception:
        result["stream_pending"] = True
    return result


@app.delete("/api/cameras/{cam}")
def deregister_camera(cam: str):
    return registry.set_retired(cam, True)


@app.post("/api/cameras/{cam}/restore")
def restore_camera(cam: str):
    return registry.set_retired(cam, False)


def session_role(token):
    if not token:
        return None
    with s.db() as c:
        row = c.execute(
            "SELECT role FROM sessions WHERE token=? AND expires>?",
            (hashlib.sha256(token.encode()).hexdigest(), time.time()),
        ).fetchone()
    return row[0] if row and row[0] in ("admin", "viewer") else None


def viewer_allowed(method, path):
    if method == "POST":
        return path == "/api/logout"
    if method != "GET":
        return False
    return path in (
        "/api/overview",
        "/api/cameras",
        "/api/recordings",
        "/api/object-events",
        "/api/events",
        "/api/timelapses/new",
    ) or path.startswith(
        ("/api/recordings/", "/api/object-events/", "/api/events/", "/api/timelapses/new/")
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path != "/api/pair":
        request.state.role = await asyncio.to_thread(
            session_role, request.cookies.get("watchtower")
        )
        if not request.state.role:
            return JSONResponse({"detail": "Pair this device to continue"}, status_code=401)
        if request.state.role == "viewer" and not viewer_allowed(request.method, path):
            return JSONResponse({"detail": "Administrator access required"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if request.headers.get("x-watchtower") != "1" or (
            origin and origin != f"{request.url.scheme}://{request.headers.get('host')}"
        ):
            return JSONResponse({"detail": "Request origin rejected"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'"
    )
    return response


class Pair(BaseModel):
    code: str = Field(min_length=8, max_length=200)


@app.post("/api/pair")
def pair(body: Pair, request: Request):
    ip = request.client.host if request.client else "unknown"
    recent = attempts[ip]
    while recent and recent[0] < time.time() - 60:
        recent.popleft()
    if len(recent) >= 5:
        raise HTTPException(429, "Too many attempts. Wait a minute.")
    recent.append(time.time())
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT value FROM settings WHERE key='pairing'").fetchone()
        entry = json.loads(row[0]) if row else None
        if (
            not entry
            or entry["expires"] <= time.time()
            or not secrets.compare_digest(
                hashlib.sha256(body.code.encode()).hexdigest(), entry["hash"]
            )
        ):
            raise HTTPException(401, "Invalid or expired pairing code")
        token = secrets.token_urlsafe(40)
        c.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        c.execute(
            "INSERT INTO sessions(token,expires,role) VALUES (?,?,?)",
            (
                hashlib.sha256(token.encode()).hexdigest(),
                time.time() + 86400 * 60,
                entry.get("role", "admin"),
            ),
        )
        c.execute("DELETE FROM settings WHERE key='pairing'")
    response = JSONResponse({"ok": True})
    response.set_cookie(
        "watchtower",
        token,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=86400 * 60,
    )
    return response


@app.post("/api/pairing-code")
def pairing_code(role: Literal["viewer", "admin"] = "viewer"):
    code = secrets.token_urlsafe(18)
    s.set_setting(
        "pairing",
        {
            "hash": hashlib.sha256(code.encode()).hexdigest(),
            "expires": time.time() + 900,
            "role": role,
        },
    )
    return {"code": code, "expires_in": 900}


@app.post("/api/logout")
def logout(request: Request):
    token = request.cookies.get("watchtower", "")
    with s.db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token=?", (hashlib.sha256(token.encode()).hexdigest(),)
        )
    response = JSONResponse({"ok": True})
    response.delete_cookie("watchtower")
    return response


@app.get("/health")
def health():
    return {
        "status": "ok",
        "mode": os.environ.get("DEPLOYMENT_MODE", "parallel"),
        "legacy_read_only": True,
    }


@app.get("/api/overview")
def overview(request: Request):
    usage = shutil.disk_usage(s.STATE)
    with s.db() as c:
        counts = dict(
            c.execute(
                "SELECT kind,count(*) FROM recordings WHERE present=1 GROUP BY kind"
            ).fetchall()
        )
        stars = c.execute("SELECT count(*) FROM recordings WHERE starred=1").fetchone()[0]
        protected = c.execute(
            "SELECT coalesce(sum(bytes),0) FROM recordings WHERE preserved IS NOT NULL AND starred=1"
        ).fetchone()[0]
        candidates = c.execute('SELECT count(*) FROM events WHERE status="unreviewed"').fetchone()[
            0
        ]
    if request.state.role == "viewer":
        return {
            "role": "viewer",
            "pairing_required": True,
            "counts": counts,
            "starred": stars,
            "candidates": candidates,
            "disk": {
                "free": usage.free,
                "used": usage.used,
                "used_percent": round(usage.used / max(usage.used + usage.free, 1) * 100, 1),
            },
        }
    return {
        "cameras": len(s.config()["cameras"]),
        "counts": counts,
        "starred": stars,
        "disk": {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "used_percent": round(usage.used / (usage.used + usage.free) * 100, 1),
        },
        "protected_bytes": protected,
        "candidates": candidates,
        "mode": os.environ.get("DEPLOYMENT_MODE", "parallel"),
        "timezone": os.environ.get("TZ", time.tzname[0]),
        "last_scan": s.setting("last_scan"),
        "worker": s.setting("worker", {}),
        "pairing_required": True,
        "role": request.state.role,
        "rekognition": rekognition.status(),
        "parcel_usage": s.setting("parcel-usage", {}),
        "notifications": s.setting("notifications", {}),
        "maintenance": s.setting("maintenance", {}),
        "recording_health": recording_health(),
    }


def recording_health():
    with s.db() as db:
        latest = dict(
            db.execute(
                "SELECT camera,max(captured) FROM recordings WHERE kind='recording' AND present=1 GROUP BY camera"
            )
        )
    return [
        {"camera": c["name"], "latest": latest.get(c["archive_name"])}
        for c in s.config()["cameras"]
    ]


def delivery_window(days: int):
    if days not in (7, 30, 90):
        raise HTTPException(422, "Choose a 7, 30 or 90 day period")
    now = time.time()
    return now - days * 86400, now


@app.get("/api/delivery-jobs")
def delivery_jobs(days: int | None = None):
    window = delivery_window(days) if days is not None else (0, time.time())
    with s.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='parcel_jobs'").fetchone():
            return []
        rows = db.execute(
            "SELECT id,camera,state,detail,created FROM parcel_jobs WHERE created BETWEEN ? AND ? ORDER BY created DESC LIMIT 50",
            window,
        ).fetchall()
    return [
        {
            "id": r["id"],
            "camera": r["camera"],
            "state": r["state"],
            "created": r["created"],
            "reason": json.loads(r["detail"]).get("reason", ""),
        }
        for r in rows
    ]


@app.post("/api/delivery-jobs/{job_id}/retry")
def retry_delivery(job_id: str):
    if not rekognition.status()["registered"]:
        raise HTTPException(409, "Register AWS Rekognition credentials in System settings first")
    with s.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='parcel_jobs'").fetchone():
            raise HTTPException(404, "Analysis not found")
        row = db.execute("SELECT * FROM parcel_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Analysis not found")
        if row["state"] not in ("inconclusive", "no_parcel", "unchanged"):
            raise HTTPException(409, "Analysis cannot be retried in its current state")
        camera(row["camera"])
        if not camera_settings(row["camera"])["delivery"]:
            raise HTTPException(409, "Enable delivery detection for this camera first")
        if not s.safe(s.LEGACY, row["path"]).is_file():
            raise HTTPException(410, "Recording has expired")
        db.execute("UPDATE parcel_jobs SET state='queued' WHERE id=?", (job_id,))
    s.audit("delivery-retry", {"id": job_id})
    return {"state": "queued"}


def camera(cam):
    for c in s.config()["cameras"]:
        if c["id"] == cam:
            return c
    raise HTTPException(404, "Camera not found")


def camera_settings(cam):
    c = camera(cam)
    return {
        "delivery": False,
        "timelapse": False,
        "roi": c.get("roi", [0.3, 0.62, 0.4, 0.37]),
        "interval": 180,
        "timelapse_start": "00:00",
        "timelapse_end": "00:00",
        "object_detection": False,
        "object_categories": ["people"],
        **s.setting("camera:" + cam, {}),
    }


@app.get("/api/cameras")
def cameras(request: Request):
    if request.state.role == "viewer":
        return [
            {"id": c["id"], "name": c["name"], "archive_name": c["archive_name"], "settings": {}}
            for c in s.config()["cameras"]
        ]
    return [
        {
            "id": c["id"],
            "name": c["name"],
            "archive_name": c["archive_name"],
            "management_url": c.get("management_url", ""),
            "delivery_capable": True,
            "settings": camera_settings(c["id"]),
            "worker_status": s.setting("detector:" + c["id"], {}),
            "object_status": s.setting("objects:" + c["id"], {}),
        }
        for c in s.config()["cameras"]
    ]


class CameraSettings(BaseModel):
    object_detection: bool = False
    object_categories: list[Literal["people", "vehicles", "animals"]] = Field(
        default=["people"], max_length=3
    )
    delivery: bool
    timelapse: bool
    roi: list[float] = Field(min_length=4, max_length=4)
    interval: int = Field(ge=30, le=3600)
    timelapse_start: str = Field(default="00:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timelapse_end: str = Field(default="00:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


class RekognitionSettings(BaseModel):
    access_key_id: str = Field(min_length=16, max_length=128, pattern=r"^[A-Z0-9]+$")
    secret_access_key: str = Field(min_length=40, max_length=128, pattern=r"^[A-Za-z0-9/+=]+$")
    region: str = Field(min_length=5, max_length=40, pattern=r"^[a-z]{2}(?:-[a-z]+)+-[0-9]+$")
    session_token: str = Field(default="", max_length=8192)


@app.get("/api/settings/rekognition")
def rekognition_status():
    return rekognition.status()


@app.put("/api/settings/rekognition")
def save_rekognition(body: RekognitionSettings):
    s.set_setting(rekognition.KEY, body.model_dump())
    s.audit("rekognition-settings", {"action": "registered"})
    return rekognition.status()


@app.delete("/api/settings/rekognition")
def remove_rekognition():
    # Credential removal and disabling cameras form one transaction.
    with s.db() as db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            (rekognition.KEY, s.encode_setting(rekognition.KEY, {})),
        )
        for row in db.execute(
            "SELECT key,value FROM settings WHERE key LIKE 'camera:%'"
        ).fetchall():
            value = json.loads(row["value"])
            value["delivery"] = False
            db.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(value), row["key"]))
    s.audit("rekognition-settings", {"action": "removed"})
    return rekognition.status()


@app.post("/api/cameras/{cam}/reset-reference")
def reset_reference(cam: str):
    camera(cam)
    s.set_setting("reference-reset:" + cam, time.time())
    s.audit("reset-reference", {"camera": cam})
    return {"ok": True}


@app.put("/api/cameras/{cam}/settings")
def update_settings(cam: str, body: CameraSettings):
    camera(cam)
    if body.delivery and not rekognition.status()["registered"]:
        raise HTTPException(
            409,
            "Register AWS Rekognition credentials in System settings before enabling delivery detection",
        )
    if body.object_detection and not body.object_categories:
        raise HTTPException(422, "Select at least one object category")
    x, y, w, h = body.roi
    if not (
        0 <= x < 1
        and 0 <= y < 1
        and 0.05 <= w <= 1
        and 0.05 <= h <= 1
        and x + w <= 1.001
        and y + h <= 1.001
    ):
        raise HTTPException(422, "Delivery zone must fit inside the image")
    s.set_setting("camera:" + cam, body.model_dump())
    s.audit("camera-settings", {"camera": cam, **body.model_dump()})
    return body


@app.get("/api/recordings")
def recordings(
    camera: str = "",
    date: str = "",
    starred: bool = False,
    kind: str = "recording",
    page: int = 0,
    categories: str = "",
):
    if page < 0 or page > 10000 or kind not in ("recording", "timelapse"):
        raise HTTPException(422, "Invalid filter")
    where = ["(present=1 OR preserved IS NOT NULL)"]
    args = []
    if not starred:
        where.append("kind=?")
        args.append(kind)
    if camera:
        where.append("camera=?")
        args.append(camera)
    if date:
        where.append("substr(captured,1,10)=?")
        args.append(date)
    if starred:
        where.append("starred=1")
    selected = [v for v in categories.split(",") if v]
    if any(v not in ("people", "vehicles", "animals") for v in selected):
        raise HTTPException(422, "Invalid category")
    if selected:
        where.append(
            "EXISTS (SELECT 1 FROM video_labels v WHERE v.recording_id=recordings.id AND v.category IN ("
            + ",".join("?" for _ in selected)
            + "))"
        )
        args.extend(selected)
    query = " AND ".join(where)
    with s.db() as c:
        total = c.execute("SELECT count(*) FROM recordings WHERE " + query, args).fetchone()[0]
        rows = c.execute(
            "SELECT id,camera,captured,bytes,starred,preserved,present,kind,(SELECT state FROM video_analysis WHERE video_analysis.id=recordings.id) AS analysis_state FROM recordings WHERE "
            + query
            + " ORDER BY captured DESC LIMIT 24 OFFSET ?",
            args + [page * 24],
        ).fetchall()
        labels = {r["id"]: [] for r in rows}
        if labels:
            placeholders = ",".join("?" for _ in labels)
            for identity, group in c.execute(
                f"SELECT DISTINCT recording_id,category FROM video_labels WHERE recording_id IN ({placeholders})",
                tuple(labels),
            ):
                labels[identity].append(group)
    return {
        "total": total,
        "page": page,
        "items": [
            {**dict(r), "preserved": bool(r["preserved"]), "categories": labels[r["id"]]}
            for r in rows
        ],
    }


class Star(BaseModel):
    enabled: bool


@app.get("/api/recordings/{rec_id}")
def recording_detail(rec_id: str):
    try:
        r = s.recording(rec_id)
        return {
            "id": r["id"],
            "starred": bool(r["starred"]),
            "protected": bool(r["starred"] and r["preserved"]),
        }
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "Recording unavailable")


@app.put("/api/recordings/{rec_id}/star")
def star(rec_id: str, body: Star):
    try:
        r = s.star(rec_id, body.enabled)
        return {
            "starred": bool(r["starred"]),
            "protected": bool(r["starred"] and r["preserved"]),
            "verified": bool(r["digest"]),
        }
    except FileNotFoundError:
        raise HTTPException(
            404, "The original recording has expired; no protected copy was created"
        )
    except (ValueError, OSError) as exc:
        log.warning("Preservation failed: %s", type(exc).__name__)
        raise HTTPException(
            409,
            str(exc)
            if isinstance(exc, ValueError)
            else "Could not preserve recording. Check storage and retry.",
        )


@app.get("/api/recordings/{rec_id}/video")
def video(rec_id: str, download: bool = False):
    try:
        path = s.media(rec_id)
        filename = Path(s.recording(rec_id)["path"]).name if download else None
        return FileResponse(path, media_type="video/mp4", filename=filename)
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "Recording unavailable")


def prune_thumbnail_cache():
    # Disposable previews can be regenerated; keep cache storage bounded by age.
    for path in (s.STATE / "thumbnail-cache").glob("*.jpg"):
        try:
            if path.stat().st_mtime < time.time() - 30 * 86400:
                path.unlink()
        except FileNotFoundError:
            pass


def generated_thumbnail(rec_id):
    cache = s.STATE / "thumbnail-cache"
    cache.mkdir(parents=True, exist_ok=True)
    target = s.safe(cache, rec_id + ".jpg")
    with thumbnail_slots:
        if target.is_file():
            return target
        source = s.media(rec_id)
        for offset in ("1", "0"):
            try:
                result = subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-threads",
                        "1",
                        "-ss",
                        offset,
                        "-i",
                        str(source),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=640:480:force_original_aspect_ratio=decrease",
                        "-f",
                        "image2pipe",
                        "-vcodec",
                        "mjpeg",
                        "-threads",
                        "1",
                        "-",
                    ],
                    capture_output=True,
                    timeout=20,
                    check=True,
                )
                with Image.open(io.BytesIO(result.stdout)) as img:
                    img.load()
                    out = io.BytesIO()
                    img.convert("RGB").save(out, "JPEG", quality=72)
                tmp = target.with_name(target.stem + "-" + secrets.token_hex(6) + ".tmp")
                try:
                    tmp.write_bytes(out.getvalue())
                    os.replace(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
                return target
            except (subprocess.SubprocessError, OSError, ValueError):
                continue
    raise OSError("Cannot extract recording preview")


@app.get("/api/recordings/{rec_id}/thumbnail")
def thumbnail(rec_id: str):
    try:
        r = s.recording(rec_id)
        saved_preview = s.safe(s.STATE / "previews", f"{rec_id}.jpg")
        if saved_preview.is_file():
            return FileResponse(saved_preview, media_type="image/jpeg")
        rel = Path(r["path"])
        source = (
            s.safe(s.LEGACY, str(Path("thumbnails") / Path(*rel.parts[1:]).with_suffix(".jpg")))
            if r["kind"] == "recording"
            else s.safe(s.LEGACY, str(rel.with_suffix(".jpg")))
        )
        try:
            with Image.open(source) as img:
                img.thumbnail((640, 480))
                out = io.BytesIO()
                img.convert("RGB").save(out, "JPEG", quality=72)
            return Response(out.getvalue(), media_type="image/jpeg")
        except (OSError, ValueError):
            return FileResponse(generated_thumbnail(rec_id), media_type="image/jpeg")
    except (OSError, ValueError):
        raise HTTPException(404, "Preview unavailable; recording may still be playable")


@app.get("/api/recordings/{rec_id}/detection-preview")
def recording_detection_preview(rec_id: str):
    from datetime import datetime

    try:
        recording = s.recording(rec_id)
        with s.db() as db:
            preview = db.execute("SELECT path FROM video_previews WHERE id=?", (rec_id,)).fetchone()
        # Reuse an existing boxed snapshot when it falls in this exact recording.
        camera = next(
            (
                c["id"]
                for c in s.config(include_retired=True)["cameras"]
                if c["archive_name"] == recording["camera"]
            ),
            None,
        )
        start = datetime.fromisoformat(recording["captured"]).timestamp()
        with s.db() as db:
            events = db.execute(
                "SELECT camera,created,image_path,detections FROM object_events WHERE camera=? AND created>=? AND created<=? ORDER BY created LIMIT 3",
                (camera, start, start + 120),
            ).fetchall()
        for event in events:
            if snapshot_recording(event, probe=True)["recording_id"] == rec_id:
                path = s.safe(s.STATE, event["image_path"])
                if path.is_file():
                    return FileResponse(path, media_type="image/jpeg")
        if preview:
            path = s.safe(s.STATE, preview["path"])
            if path.is_file():
                return FileResponse(path, media_type="image/jpeg")
        return thumbnail(rec_id)
    except (OSError, ValueError):
        raise HTTPException(404, "Preview unavailable")


@app.get("/api/cameras/{cam}/snapshot")
async def snapshot(cam: str):
    camera(cam)
    try:
        await registry.ensure_streams(GO2RTC, cam)
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(
                GO2RTC + "/api/frame.jpeg", params={"src": cam + "_main", "width": 960}
            )
            r.raise_for_status()
        return Response(r.content, media_type="image/jpeg")
    except Exception:
        raise HTTPException(502, "Camera preview is temporarily unavailable")


@app.websocket("/api/live/{cam}")
async def live(ws: WebSocket, cam: str):
    origin = ws.headers.get("origin", "")
    if origin not in (
        f"http://{ws.headers.get('host')}",
        f"https://{ws.headers.get('host')}",
    ) or not session_role(ws.cookies.get("watchtower")):
        await ws.close(code=1008)
        return
    try:
        connection_revision = camera(cam).get("revision", 0)
    except HTTPException:
        await ws.close(code=1008)
        return
    quality = "main" if ws.query_params.get("quality") == "main" else "sub"
    await ws.accept()
    try:
        await registry.ensure_streams(GO2RTC, cam)
        url = (
            GO2RTC.replace("http://", "ws://").replace("https://", "wss://")
            + f"/api/ws?src={cam}_{quality}"
        )
        async with websockets.connect(url, max_size=8 * 1024 * 1024) as upstream:

            async def send():
                while True:
                    data = await ws.receive_text()
                    if len(data) > 100000:
                        break
                    msg = json.loads(data)
                    if msg.get("type") not in ("webrtc/offer", "webrtc/candidate", "mse", "mp4"):
                        continue
                    await upstream.send(data)

            async def receive():
                async for msg in upstream:
                    if isinstance(msg, bytes):
                        await ws.send_bytes(msg)
                    else:
                        parsed = json.loads(msg)
                        if parsed.get("type") == "error":
                            parsed["value"] = "Stream unavailable. Reconnecting…"
                        await ws.send_text(json.dumps(parsed))

            async def watch_registration():
                while True:
                    await asyncio.sleep(2)
                    if not await asyncio.to_thread(session_role, ws.cookies.get("watchtower")):
                        return
                    if camera(cam).get("revision", 0) != connection_revision:
                        return

            tasks = [
                asyncio.create_task(send()),
                asyncio.create_task(receive()),
                asyncio.create_task(watch_registration()),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except Exception:
        pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass


@app.get("/api/object-events")
def object_events(categories: str = ""):
    from .objects import GROUPS, classes_for

    groups = set(filter(None, categories.split(",")))
    if groups.difference(GROUPS):
        raise HTTPException(422, "Invalid category")
    classes = classes_for(groups)
    query = "SELECT id,camera,created,detections FROM object_events"
    if classes:
        slots = ",".join("?" for _ in classes)
        query += f" WHERE EXISTS (SELECT 1 FROM json_each(detections) d WHERE json_extract(d.value,'$.class') IN ({slots}))"
    query += " ORDER BY created DESC LIMIT 100"
    cameras = {c["id"]: c["archive_name"] for c in s.config(include_retired=True)["cameras"]}
    with s.db() as db:
        rows = db.execute(query, classes).fetchall()
        return [
            {
                **dict(row),
                "detections": json.loads(row["detections"]),
                "recording_id": snapshot_recording(row, connection=db, cameras=cameras)[
                    "recording_id"
                ],
            }
            for row in rows
        ]


DURATION_SLOTS = threading.BoundedSemaphore(2)


def snapshot_recording(event, probe=False, *, connection=None, cameras=None):
    import math
    from datetime import datetime

    if cameras is None:
        cameras = {
            cam["id"]: cam["archive_name"] for cam in s.config(include_retired=True)["cameras"]
        }
    when = datetime.fromtimestamp(event["created"]).isoformat()
    with nullcontext(connection) if connection is not None else s.db() as db:
        candidates = db.execute(
            """SELECT r.id,r.captured,coalesce(m.duration,a.duration) AS duration FROM recordings r
            LEFT JOIN video_metadata m ON m.id=r.id LEFT JOIN video_analysis a ON a.id=r.id
            WHERE camera=? AND kind='recording' AND (present=1 OR preserved IS NOT NULL) AND captured<=?
            ORDER BY captured DESC LIMIT 5""",
            (cameras.get(event["camera"], event["camera"]), when),
        ).fetchall()
    pending = False
    for row in candidates:
        offset = event["created"] - datetime.fromisoformat(row["captured"]).timestamp()
        duration = row["duration"]
        if duration is None and probe:
            try:
                path = s.media(row["id"])
                before = path.stat()
                if time.time() - before.st_mtime < 30:
                    pending = True
                    continue
                with DURATION_SLOTS:
                    info = json.loads(
                        subprocess.check_output(
                            [
                                "ffprobe",
                                "-v",
                                "error",
                                "-show_entries",
                                "format=duration",
                                "-of",
                                "json",
                                str(path),
                            ],
                            timeout=8,
                        )
                    )
                duration = float(info["format"]["duration"])
                after = path.stat()
                if (
                    not math.isfinite(duration)
                    or duration <= 0
                    or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
                ):
                    pending = True
                    continue
                with nullcontext(connection) if connection is not None else s.db() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO video_metadata VALUES (?,?)", (row["id"], duration)
                    )
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pending = True
                continue
        if duration is not None and 0 <= offset <= duration:
            if "detections" in event.keys():
                from .recording_objects import category

                with nullcontext(connection) if connection is not None else s.db() as db:
                    for d in json.loads(event["detections"]):
                        group = category(d.get("class"))
                        if group:
                            db.execute(
                                "INSERT OR IGNORE INTO video_labels VALUES (?,?,?,?,?)",
                                (row["id"], group, d["label"], offset, d.get("confidence", 0)),
                            )
            return {"recording_id": row["id"], "status": "available"}
    return {"recording_id": None, "status": "pending" if pending else "unavailable"}


@app.get("/api/object-events/{event_id}/recording")
def object_event_recording(event_id: str):
    with s.db() as db:
        row = db.execute(
            "SELECT camera,created FROM object_events WHERE id=?", (event_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Snapshot unavailable")
    return snapshot_recording(row, probe=True)


@app.get("/api/object-events/{event_id}/image")
def object_event_image(event_id: str):
    with s.db() as c:
        row = c.execute("SELECT image_path FROM object_events WHERE id=?", (event_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    path = s.safe(s.STATE, row[0])
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/events")
def events():
    with s.db() as c:
        rows = c.execute(
            "SELECT id,camera,created,reason,status FROM events ORDER BY created DESC LIMIT 100"
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/events/history")
def delivery_history(days: int = 30, page: int = 0):
    window = delivery_window(days)
    limit = 20
    if page < 0 or page > 2**31 - 1:
        raise HTTPException(422, "Invalid page")
    with s.db() as db:
        # Use the same snapshot for totals and cards, even during concurrent reviews.
        db.execute("BEGIN")
        counts = {"delivery": 0, "false_alarm": 0, "unreviewed": 0}
        counts.update(
            db.execute(
                "SELECT status,count(*) FROM events WHERE created BETWEEN ? AND ? GROUP BY status",
                window,
            ).fetchall()
        )
        rows = db.execute(
            "SELECT id,camera,created,reason,status FROM events WHERE created BETWEEN ? AND ? "
            "ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
            (*window, limit, page * limit),
        ).fetchall()
    return {"counts": counts, "items": [dict(row) for row in rows], "page_size": limit}


class Review(BaseModel):
    status: str


@app.put("/api/events/{event_id}")
def review_event(event_id: str, body: Review):
    if body.status not in ("delivery", "false_alarm", "unreviewed"):
        raise HTTPException(422, "Invalid review")
    with s.db() as c:
        result = c.execute("UPDATE events SET status=? WHERE id=?", (body.status, event_id))
        if result.rowcount != 1:
            raise HTTPException(404, "Event not found")
    s.audit("review", {"id": event_id, "status": body.status})
    return {"ok": True}


@app.get("/api/events/{event_id}/{which}")
def event_image(event_id: str, which: str):
    if which not in ("before", "after"):
        raise HTTPException(404)
    with s.db() as c:
        r = c.execute(
            "SELECT before_path,after_path FROM events WHERE id=?", (event_id,)
        ).fetchone()
    if not r:
        raise HTTPException(404)
    return FileResponse(s.safe(s.STATE, r[0 if which == "before" else 1]), media_type="image/jpeg")


@app.get("/api/timelapses/new")
def new_timelapses():
    root = s.STATE / "timelapses"
    items = []
    if root.exists():
        for p in root.glob("*/*.mp4"):
            if not p.name.endswith(".partial.mp4"):
                items.append({"camera": p.parent.name, "date": p.stem, "bytes": p.stat().st_size})
    return sorted(items, key=lambda r: r["date"], reverse=True)


@app.get("/api/timelapses/new/{cam}/{day}")
def new_timelapse_video(cam: str, day: str, download: bool = False):
    registry.entry(cam)
    try:
        time.strptime(day, "%Y-%m-%d")
        p = s.safe(s.STATE / "timelapses", f"{cam}/{day}.mp4")
        if not p.is_file():
            raise ValueError()
        return FileResponse(
            p, media_type="video/mp4", filename=f"{cam}-{day}-timelapse.mp4" if download else None
        )
    except ValueError:
        raise HTTPException(404)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
