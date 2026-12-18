"""Bounded, verified HTTP and a data-only cache shared by public sources."""

import hashlib
import json
import re
import ssl
import time
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from .config import endpoint

DAY = 86400


def redact(text, cfg):
    for k in ("api_key", "search_key", "provider_key"):
        secret = cfg.get(k)
        if secret and (len(secret) >= 6 or text == secret):
            text = text.replace(secret, "[隐藏]")
        elif secret:
            text = re.sub(r"(?<!\w)" + re.escape(secret) + r"(?!\w)", "[隐藏]", text)
    return re.sub(r"(?i)\b(?:bearer\s+|sk-|api[_-]?key[=: ]+)\S+", "[隐藏]", text)


def clean(value, cfg):
    if isinstance(value, str):
        return redact(value, cfg)
    if isinstance(value, dict):
        return {str(k): clean(v, cfg) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(x, cfg) for x in value]
    return value


class SourceRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Upstream Rover symlink redirects to APMrover2, on the same verified host.
        root = "https://autotest.ardupilot.org/Parameters/"
        if req.full_url == root + "Rover/apm.pdef.json" and newurl == root + "APMrover2/apm.pdef.json":
            return Request(newurl)
        return None


def fetch(url, headers, *, payload=None, text=False, timeout=15):
    endpoint(url.split("?")[0])
    local = urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")
    data = None
    if payload is not None:
        headers = {**headers, "Content-Type": "application/json"}
        data = json.dumps(payload, allow_nan=False).encode()
    request = Request(url, data=data, headers={"User-Agent": "FlightLog/1", **headers})
    client = build_opener(
        SourceRedirect(),
        HTTPSHandler(context=ssl.create_default_context()),
        ProxyHandler({} if local else None),
    )
    limit = 256_000 if text else 12_000_000
    try:
        with client.open(request, timeout=timeout) as res:
            raw = res.read(limit + 1)
    except HTTPError as exc:
        exc.close()
        raise OSError("上游暂不可用") from None
    if len(raw) > limit:
        raise ValueError("上游数据过大")
    return raw.decode("utf-8-sig") if text else json.loads(raw)


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def cached(conn, kind, identity, cfg, loader, *, ttl=DAY, disabled=None):
    """Hash query identity, never headers. Old connections can still read public_cache."""
    key = hashlib.sha256(identity.encode()).hexdigest()
    now = int(time.time())
    modern = conn.execute("SELECT 1 FROM sqlite_master WHERE name='web_cache'").fetchone()
    row = None
    if modern:
        row = conn.execute(
            """SELECT payload_json,fetched_at,expires_at FROM web_cache
                            WHERE cache_key=? AND source_type=?""",
            (key, kind),
        ).fetchone()
    else:
        conn.execute("""CREATE TABLE IF NOT EXISTS public_cache(
            id TEXT PRIMARY KEY,kind TEXT,fetched INTEGER,payload TEXT)""")
    if not row and conn.execute("SELECT 1 FROM sqlite_master WHERE name='public_cache'").fetchone():
        row = conn.execute(
            """SELECT payload,datetime(fetched,'unixepoch'),datetime(fetched+86400,'unixepoch')
                         FROM public_cache WHERE id=? AND kind=?""",
            (key, kind),
        ).fetchone()
    if row and not cfg.get("refresh"):
        try:
            start, end = (
                int(datetime.fromisoformat(x).replace(tzinfo=timezone.utc).timestamp()) for x in row[1:]
            )
            if start <= now < min(end, start + ttl):
                return clean(json.loads(row[0]), cfg), "cache", start
        except (TypeError, ValueError, OverflowError, RecursionError):
            pass
    if not cfg["online"] or disabled:
        return None, disabled if cfg["online"] else "offline", None
    try:
        data = clean(loader(), cfg)
        blob = json.dumps(data, ensure_ascii=False, allow_nan=False)
    except (
        OSError,
        HTTPException,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ValueError,
        RecursionError,
        OverflowError,
    ):
        return None, "unavailable", None
    with conn:
        if modern:
            conn.execute(
                "INSERT OR REPLACE INTO web_cache VALUES(?,?,?,?,?)",
                (key, kind, blob, iso(now), iso(now + ttl)),
            )
        else:
            conn.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?,?)", (key, kind, now, blob))
    return data, "network", now
