"""Camera inventory overlay. Imported configuration remains untouched."""

import asyncio
import hashlib
import ipaddress
import json
import os
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr

from . import storage as s


class Registration(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    main_url: SecretStr
    sub_url: SecretStr = SecretStr("")
    username: SecretStr = SecretStr("")
    password: SecretStr = SecretStr("")
    management_url: str = Field(default="", max_length=2048)


def connection(raw, username="", password=""):
    try:
        raw = raw.strip()
        u = urlsplit(raw)
        if u.scheme not in ("rtsp", "rtsps") or not u.hostname or u.fragment or "#" in raw:
            raise ValueError()
        if u.username is not None or u.password is not None:
            raise ValueError()
        if any(ord(c) < 33 for c in raw) or u.port == 0:
            raise ValueError()
        host = u.hostname.lower()
        if host == "localhost" or host.endswith(".localhost"):
            raise ValueError()
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            addr = None
        if addr and (
            addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast
        ):
            raise ValueError()
        auth = (quote(username, safe="") + ":" + quote(password, safe="") + "@") if username else ""
        if password and not username:
            raise ValueError()
        return urlunsplit((u.scheme, auth + u.netloc, u.path, u.query, ""))
    except (ValueError, TypeError):
        raise HTTPException(
            422,
            "Enter an RTSP or RTSPS camera URL without credentials or fragments. Use the username and password fields separately.",
        )


def sources(body):
    main = connection(
        body.main_url.get_secret_value(),
        body.username.get_secret_value(),
        body.password.get_secret_value(),
    )
    sub = body.sub_url.get_secret_value().strip()
    return {
        "main": main,
        "sub": connection(sub, body.username.get_secret_value(), body.password.get_secret_value())
        if sub
        else main,
    }


def public(c):
    return {
        k: c[k]
        for k in ("id", "name", "archive_name", "delivery_capable", "management_url")
        if k in c
    }


def register(body):
    streams = sources(body)
    management_url = management_address(body.management_url)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Enter a camera name")
    with s.LOCK:
        entries = s.setting("camera-registry", {})
        all_cams = s.config(include_retired=True)["cameras"]
        if any(c["name"].casefold() == name.casefold() for c in all_cams):
            raise HTTPException(
                409,
                "A camera with this name already exists. Restore it if it was deregistered, or choose another name.",
            )
        key = "cam_" + secrets.token_hex(6)
        entries[key] = {
            "id": key,
            "name": name,
            "archive_name": key,
            "delivery_capable": True,
            "sources": streams,
            "management_url": management_url,
        }
        s.set_setting("camera-registry", entries)
        s.audit("register-camera", {"camera": key, "name": name})
    return public(entries[key])


def set_retired(cam, retired):
    with s.LOCK:
        if not any(c["id"] == cam for c in s.config(include_retired=True)["cameras"]):
            raise HTTPException(404, "Camera not found")
        hidden = set(s.setting("retired-cameras", []))
        if retired:
            hidden.add(cam)
            settings = s.setting("camera:" + cam, {})
            settings.update(delivery=False, timelapse=False, object_detection=False)
            s.set_setting(
                "camera:" + cam, {"roi": [0.3, 0.62, 0.4, 0.37], "interval": 180, **settings}
            )
        else:
            hidden.discard(cam)
        s.set_setting("retired-cameras", sorted(hidden))
        s.audit("deregister-camera" if retired else "restore-camera", {"camera": cam})
    return {"ok": True}


async def ensure_streams(base, cam):
    async with STREAM_LOCK:
        await _ensure_streams(base, cam)


STREAM_LOCK = asyncio.Lock()
APPLIED = {}


async def _ensure_streams(base, cam):
    entry = s.setting("camera-registry", {}).get(cam)
    if not entry:
        return
    fingerprint = hashlib.sha256(json.dumps(entry["sources"], sort_keys=True).encode()).hexdigest()
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(base + "/api/streams")
        response.raise_for_status()
        existing = response.json()
        for quality, source in entry["sources"].items():
            name = cam + "_" + quality
            if name in existing and APPLIED.get((base, cam)) == fingerprint:
                # A restarted service can return an imported URL under the same name.
                producers = (existing[name] or {}).get("producers") or []
                if any(p.get("url") == source for p in producers):
                    continue
            if name in existing and APPLIED.get((base, cam)) != fingerprint:
                # Replace the runtime mapping; existing viewers close via revision checks.
                # A 400 can follow successful deletion because the config is read-only.
                await client.delete(base + "/api/streams", params={"src": name})
            # Reapply missing or changed sources after a streaming service restart.
            response = await client.patch(
                base + "/api/streams", params={"name": name, "src": source}
            )
            response.raise_for_status()
        APPLIED[(base, cam)] = fingerprint


async def probe(base, body):
    return await probe_sources(base, sources(body))


async def probe_sources(base, streams):
    # Use an isolated temporary stream and remove it after the preview request.
    results = []
    async with httpx.AsyncClient(timeout=20) as client:
        for quality, source in streams.items():
            temporary = "test_" + secrets.token_hex(12)
            try:
                response = await client.get(
                    base + "/api/frame.jpeg",
                    params={"src": source, "name": temporary, "width": 320},
                )
                ok = response.status_code == 200 and response.content.startswith(b"\xff\xd8")
            except httpx.HTTPError:
                ok = False
            finally:
                try:
                    # go2rtc removes the runtime entry before trying to update its
                    # read-only config. That latter step may return HTTP 400.
                    await client.delete(base + "/api/streams", params={"src": temporary})
                except httpx.HTTPError:
                    pass
            results.append({"quality": quality, "ok": ok})
    return {
        "ok": all(r["ok"] for r in results),
        "streams": results,
        "message": "Both streams returned a preview. H.264 is recommended for browser playback."
        if all(r["ok"] for r in results)
        else "Could not obtain a preview. Check the address, credentials, camera RTSP setting, and network connection.",
    }


class CameraEdit(Registration):
    password_mode: Literal["keep", "replace", "clear"] = "keep"
    revision: int = Field(default=0, ge=0)


def entry(cam):
    for c in s.config(include_retired=True)["cameras"]:
        if c["id"] == cam:
            return c
    raise HTTPException(404, "Camera not found")


def stored_sources(c):
    if "sources" in c:
        return c["sources"]
    path = Path(os.environ.get("STREAM_CONFIG_PATH", "./.runtime/go2rtc.yaml"))
    try:
        imported = json.loads(path.read_text())["streams"]
        result = {q: imported[c["id"] + "_" + q] for q in ("main", "sub")}
        if not all(isinstance(v, str) for v in result.values()):
            raise ValueError()
        return result
    except (OSError, ValueError, KeyError):
        raise HTTPException(
            503,
            "Imported connection details are unavailable. Check the server configuration mount.",
        )


def without_credentials(source):
    u = urlsplit(source)
    return urlunsplit((u.scheme, u.netloc.rsplit("@", 1)[-1], u.path, u.query, ""))


def editable(cam):
    c = entry(cam)
    streams = stored_sources(c)
    return {
        **public(c),
        "main_url": without_credentials(streams["main"]),
        "sub_url": without_credentials(streams["sub"]),
        "username": unquote(urlsplit(streams["main"]).username or ""),
        "has_password": any(urlsplit(v).password for v in streams.values()),
        "revision": c.get("revision", 0),
    }


def edited_sources(c, body):
    old = stored_sources(c)
    result = {}
    for quality, raw in [
        ("main", body.main_url.get_secret_value()),
        ("sub", body.sub_url.get_secret_value()),
    ]:
        if quality == "sub" and not raw.strip():
            result["sub"] = result["main"]
            continue
        password = (
            unquote(urlsplit(old[quality]).password or "")
            if body.password_mode == "keep"
            else body.password.get_secret_value()
            if body.password_mode == "replace"
            else ""
        )
        result[quality] = connection(raw, body.username.get_secret_value(), password)
    return result


def edit(cam, body):
    with s.LOCK:
        c = entry(cam)
        if body.revision != c.get("revision", 0):
            raise HTTPException(
                409, "Camera changed since this form opened. Reopen it and try again."
            )
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Enter a camera name")
        if any(
            x["id"] != cam and x["name"].casefold() == name.casefold()
            for x in s.config(include_retired=True)["cameras"]
        ):
            raise HTTPException(409, "A camera with this name already exists.")
        streams = edited_sources(c, body)
        updated = {
            **c,
            "name": name,
            "sources": streams,
            "management_url": management_address(body.management_url),
            "revision": c.get("revision", 0) + 1,
        }
        entries = s.setting("camera-registry", {})
        entries[cam] = updated
        s.set_setting("camera-registry", entries)
        s.audit("edit-camera", {"camera": cam, "name": name})
        return public(updated)


def management_address(value):
    value = value.strip()
    if not value:
        return ""
    try:
        u = urlsplit(value)
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username is not None
            or u.password is not None
            or u.port == 0
            or any(ord(c) < 33 for c in value)
        ):
            raise ValueError()
        return value
    except ValueError:
        raise HTTPException(
            422, "Management URL must be an HTTP or HTTPS address without embedded credentials."
        )
