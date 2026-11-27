"""The Starlette app: `uvicorn pagelog.service.app:app` (see `pagelog.service` for the start).

Limits (G3): every request body is capped at 64 KB (413). `/`, `POST /check` and `/verify/*`
share one limit of 300 requests a minute; when the config trusts `Fly-Client-IP`, each client
IP also has 30 a minute (429). `/` is cached for 60 seconds. `/cron` takes one call per job per 5 minutes.
Time comes from `core.clock` (seam S3). No route makes a paid call; `/cron` and `/tg` start
child jobs that do.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from pagelog.core import home
from pagelog.core import interfaces as I
from pagelog.design import CSS
from pagelog.service import jobs, pages
from pagelog.service.tg import tg

MAX_BODY = 64 * 1024
PER_IP, SHARED = 30, 300  # requests a minute
CACHE_S = 60
CRON_GAP = timedelta(minutes=5)
CRON_SECRET, CRON_HEADER = "cron", "X-Pagelog-Cron"
CRON_JOBS = {"check": ["check", "--all"], "summary": ["summary"]}
RECEIPTS_SHOWN = 20
RECEIPT_ID = re.compile(r"([a-z0-9-]+)/(\d{8}T\d{6}Z)")
_VERIFY = re.compile(r"([a-z0-9-]+/\d{8}T\d{6}Z)(?:/(receipt\.json|copy|previous))?")
_LAGOS = ZoneInfo("Africa/Lagos")  # ledger days are Lagos dates
_MEDIA = {".md": "text/markdown; charset=utf-8", ".json": "application/json"}


def demo_pricing_path():
    """`/home/sprite/pagelog/demo_pricing.html` on the Sprite: outside the synced repo."""
    return home() / "demo_pricing.html"


def sample_data() -> bool:
    """TC41 c: set PAGELOG_SAMPLE_DATA=1 when the store holds sample or fixture receipts."""
    return os.environ.get("PAGELOG_SAMPLE_DATA") == "1"


# ---------- per-minute limits and the home page cache ----------

class Limits:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.minute: int | None = None
        self.counts: dict[str, int] = {}
        self.trust = False
        self.page: tuple[datetime, str] | None = None

    def _new_minute(self, minute: int) -> None:
        """Reset the counts and read the trust flag, once a minute. A config that does not
        load applies the shared cap only, with one ledger line."""
        self.minute, self.counts = minute, {}
        try:
            self.trust = I.config_load().trust_fly_client_ip
        except (ValueError, OSError, TypeError) as e:
            self.trust = False
            I.ledger_append({"event": "limits_config_not_loaded", "what": type(e).__name__})

    def allow(self, request: Request) -> bool:
        """Every request counts against the shared cap. The per-IP cap applies only when the
        config trusts `Fly-Client-IP` (Q-12-14): any client can send that header."""
        minute = int(I.clock_now().timestamp() // 60)
        with self.lock:
            if minute != self.minute:
                self._new_minute(minute)
            ip = request.headers.get("fly-client-ip", "").strip() if self.trust else ""
            ok = True
            for key, cap in (("shared", SHARED), (f"ip:{ip}", PER_IP)) if ip else \
                    (("shared", SHARED),):
                self.counts[key] = self.counts.get(key, 0) + 1
                ok = ok and self.counts[key] <= cap
            return ok


LIMITS = Limits()


def _error(code: int) -> HTMLResponse:
    return HTMLResponse(pages.error(code), status_code=code)


def _limited(request: Request) -> HTMLResponse | None:
    return None if LIMITS.allow(request) else _error(429)


# ---------- / and POST /check ----------

def home_page(request: Request) -> Response:
    if (over := _limited(request)) is not None:
        return over
    now = I.clock_now()
    with LIMITS.lock:
        cached = LIMITS.page
    if cached and timedelta(0) <= now - cached[0] < timedelta(seconds=CACHE_S):
        return HTMLResponse(cached[1])
    html = pages.home(I.store_list_receipts(RECEIPTS_SHOWN), I.config_load().video_url,
                      sample_data())
    with LIMITS.lock:
        LIMITS.page = (now, html)
    return HTMLResponse(html)


def _valid_id(rid: str) -> bool:
    """`<watch>/<UTC>` whose watch part is already a slug, so no two ids name one file."""
    m = RECEIPT_ID.fullmatch(rid)
    if not m:
        return False
    try:
        return I.store_slug(m.group(1)) == m.group(1)
    except ValueError:  # for example "-" or "--": nothing left after slugging
        return False


def _receipt_bytes(rid: str) -> bytes | None:
    watch, stamp = RECEIPT_ID.fullmatch(rid).groups()
    try:
        return I.store_read_cache(watch, f"{stamp}.json")
    except FileNotFoundError:
        return None


async def check(request: Request) -> Response:
    if (over := _limited(request)) is not None:
        return over
    try:
        async with request.form(max_files=0, max_fields=10) as form:
            rid = str(form.get("id", "")).strip()
    except Exception:  # a body the form parser refuses
        return _error(400)
    if not _valid_id(rid):
        return _error(400)
    if _receipt_bytes(rid) is None:
        return _error(404)
    return RedirectResponse(f"/verify/{rid}", status_code=303)


# ---------- /verify ----------

def _previous_name(r: dict[str, Any]) -> str | None:
    path = (r.get("previous") or {}).get("box_path") or ""
    return path.rsplit("/", 1)[-1] or None


def _file(watch: str, name: str | None) -> bytes | None:
    if not name:
        return None
    try:
        return I.store_read_cache(watch, name)
    except (FileNotFoundError, ValueError):
        return None


def verify(request: Request) -> Response:
    if (over := _limited(request)) is not None:
        return over
    m = _VERIFY.fullmatch(request.path_params["rest"])
    if not m or not _valid_id(m.group(1)):
        return _error(400)
    rid, part = m.groups()
    raw = _receipt_bytes(rid)
    if raw is None:
        return _error(404)
    r = I.receipt_load(raw)
    watch = rid.split("/", 1)[0]
    if part == "receipt.json":
        return _download(raw, f"{rid.split('/', 1)[1]}.json")
    name = r.get("copy_filename") if part in (None, "copy") else _previous_name(r)
    data = _file(watch, name)
    if part is not None:
        return _download(data, name) if data is not None else _error(404)
    previous = _file(watch, _previous_name(r))
    try:
        out = I.verify_recheck(data, previous, r)
    except ValueError as e:  # for example "needs the previous copy"
        out = {"result": "MISMATCH", "reason": str(e)}
    copy_sha = hashlib.sha256(data).hexdigest() if data is not None else None
    return HTMLResponse(pages.verify(r, out, copy_sha, sample_data(), I.config_load().public_url))


def _download(data: bytes, name: str) -> Response:
    media = _MEDIA.get(os.path.splitext(name)[1], "application/octet-stream")
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"",
                             "X-Content-Type-Options": "nosniff"})


# ---------- /demo/pricing ----------

def demo_pricing(request: Request) -> Response:
    try:
        return HTMLResponse(demo_pricing_path().read_bytes())
    except FileNotFoundError:
        return Response("not found", status_code=404, media_type="text/plain")


# ---------- /cron ----------

_CRON_LOCK = threading.Lock()
_RUNNING: set[str] = set()  # cron jobs this process is running now
_ENDS = ("done", "missed", "failed")


def _slots(job: str) -> list[dict[str, Any]]:
    now = I.clock_now()
    days = sorted({(now - timedelta(days=1)).astimezone(_LAGOS).date().isoformat(),
                   now.astimezone(_LAGOS).date().isoformat()})
    lines = [x for d in days for x in I.ledger_read(d)]
    return [x for x in lines if x.get("event") == "slot" and x.get("job") == job]


def cron(request: Request) -> Response:
    if not I.secrets_check(CRON_SECRET, request.headers.get(CRON_HEADER, "")):
        return Response(status_code=401)
    job = request.query_params.get("job", "check")
    if job not in CRON_JOBS:
        return Response(status_code=400)
    now = I.clock_now()
    with _CRON_LOCK:
        slots = _slots(job)
        started = [x for x in slots if x.get("status") == "started"]
        last = started[-1] if started else None
        if last and now - datetime.fromisoformat(last["utc"]) < CRON_GAP:
            I.ledger_append({"event": "slot", "job": job, "status": "doubled"})
            return Response(status_code=429)
        if job in _RUNNING:  # never two runs of one job: paid calls and alerts would double
            I.ledger_append({"event": "slot", "job": job, "status": "busy"})
            return Response(status_code=429)
        if last and not any(x.get("status") in _ENDS for x in slots[slots.index(last) + 1:]):
            I.ledger_append({"event": "slot", "job": job, "status": "recovered",
                             "slot_utc": last["utc"]})
        I.ledger_append({"event": "slot", "job": job, "status": "started"})
        _RUNNING.add(job)
    name = f"pagelog-{job}-{I.clock_stamp(now).lower()}"
    return Response(status_code=202, background=BackgroundTask(_cron_job, job, name))


def _cron_job(job: str, name: str) -> None:
    try:
        jobs.run("slot", job, name, CRON_JOBS[job])
    finally:
        with _CRON_LOCK:
            _RUNNING.discard(job)


# ---------- app ----------

def _css(request: Request) -> Response:
    return FileResponse(CSS, media_type="text/css")


routes = [
    Route("/", home_page, methods=["GET"]),
    Route("/check", check, methods=["POST"]),
    Route("/verify/{rest:path}", verify, methods=["GET"]),
    Route("/demo/pricing", demo_pricing, methods=["GET"]),
    Route("/cron", cron, methods=["POST"]),
    Route("/tg", tg, methods=["POST"]),
    # Q-06-12: pagelog.css and static/ share one parent path, so url(static/fonts/...) resolves.
    Route("/pagelog.css", _css, methods=["GET"]),
    Mount("/static", app=StaticFiles(directory=CSS.with_name("static")), name="static"),
]

@contextlib.asynccontextmanager
async def _lifespan(app: Starlette):
    yield
    jobs.stop_all()  # a clean stop kills running child jobs (N3)


app = Starlette(routes=routes, max_body_size=MAX_BODY, lifespan=_lifespan)
