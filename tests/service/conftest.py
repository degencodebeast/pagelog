"""Service tests: a temp PAGELOG_HOME, a fixed clock (S3), secret hashes in a temp
`secrets.toml`, fake job runner and Task hold, and every paid path made to fail loudly."""
import hashlib
import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from pagelog.core import cards, config, gateway, interfaces, receipt, secrets, store
from pagelog.service import app as service_app
from pagelog.service import jobs

FIX = Path(__file__).parent.parent / "fixtures"
CHAT = "CHAT-ID-77001"
CRON_KEY, TG_KEY = "cron-secret-for-tests", "tg-secret-for-tests"
NOW = "2026-11-27T10:00:30+00:00"
FILL = "Every plan includes email support, a shared inbox, usage reports and a monthly invoice. " * 3
PAGE_A = f"# Plans\nPrice: $20 per month\n{FILL}\n"
PAGE_B = f"# Plans\nPrice: $30 per month\n{FILL}\n"


def _paid(*a, **k):
    raise AssertionError("a service route made a gateway or paid call")


@pytest.fixture(autouse=True)
def _jobs_inline(monkeypatch):
    """Jobs run inline in tests so their ledger lines exist when the request returns; the
    uvicorn test runs them in threads."""
    monkeypatch.setattr(jobs, "IN_THREAD", False)
    monkeypatch.setattr(jobs, "_STOPPING", jobs.threading.Event())


def pr_attempted(card_id):
    """The rule of `release_pr_attempted` (core ticket 05l, not merged): an approve receipt
    whose first tool call is the `pr_attempt` entry for this card. Read from the real cache."""
    watch = store.slug(cards.get(card_id).plan["package"])
    d = store.cache_dir(watch)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        r = json.loads(f.read_text())
        first = (r.get("tool_calls") or [{}])[0]
        if r.get("kind") == "approve" and first == {"tool": "pr_attempt", "card_id": card_id}:
            return True
    return False


@pytest.fixture(autouse=True)
def _attempted(monkeypatch):
    """Q-13b-11: removed when ticket 05l adds `interfaces.release_pr_attempted`."""
    monkeypatch.setattr(interfaces, "release_pr_attempted", pr_attempted, raising=False)


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", NOW)
    monkeypatch.delenv("PAGELOG_SAMPLE_DATA", raising=False)
    monkeypatch.setattr(service_app, "LIMITS", service_app.Limits())
    config.set_value("chat_id", CHAT)
    secrets.set_hash("cron", hashlib.sha256(CRON_KEY.encode()).hexdigest())
    secrets.set_hash("tg", hashlib.sha256(TG_KEY.encode()).hexdigest())
    return tmp_path


@pytest.fixture
def no_paid(monkeypatch):
    """Any gateway, direct, scorer, alert or agent call fails the test."""
    for name in ("gateway_call", "gateway_urls", "direct_call", "watch_score", "watch_fetch",
                 "alert_send", "alert_fix_card", "release_investigate", "release_dispatch"):
        monkeypatch.setattr(interfaces, name, _paid)
    monkeypatch.setattr(gateway, "call", _paid)


@pytest.fixture
def ran(monkeypatch):
    """Fake child jobs and Task hold. `ran["args"]` lists each job's argv."""
    seen = {"args": [], "holds": [], "released": [], "hold_fails": False, "spawn_fails": False}

    def hold(name):
        if seen["hold_fails"]:
            raise OSError("Tasks API answered 500")
        seen["holds"].append(name)

    monkeypatch.setattr(jobs, "HOLD", hold)
    monkeypatch.setattr(jobs, "BEAT", lambda name, stop: None)
    monkeypatch.setattr(jobs, "RELEASE", lambda name: seen["released"].append(name))
    def spawn(args):
        if seen["spawn_fails"]:
            raise OSError("exec format error")
        seen["args"].append(args)
        return args

    monkeypatch.setattr(jobs, "SPAWN", spawn)
    monkeypatch.setattr(jobs, "WAIT", lambda proc: 0)
    return seen


@pytest.fixture
def client(home):
    return TestClient(service_app.app)


def put_receipt(r: dict) -> dict:
    """Write a receipt straight into the cache, as `core.receipt.write` leaves it."""
    receipt.validate(r)
    d = Path(store.cache_dir(r["watch"]))
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{r['stamp']}.json").write_bytes(receipt.to_bytes(r))
    return r


@pytest.fixture(name="put")
def _put():
    return put_receipt


@pytest.fixture
def loop(home, monkeypatch):
    """The real watch loop on fake transports: two checks give an ALERT receipt with a copy
    and a previous copy in the cache."""
    from pagelog import watch
    from pagelog.watch import scoring
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    monkeypatch.setattr(scoring, "score", lambda c: {
        "score": 2, "reason": "fake", "requested_model": "m", "model": "m", "provider": "p",
        "usage": None, "cost_usd": 0.0, "error": None, "refusal": None})
    monkeypatch.setattr(interfaces, "alert_send", lambda r: {
        "message_id": 7, "date": 1795000000,
        "prefix": r["hashes"]["file_sha256"]["value"][:16], "prefix_of": "file_sha256"})
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")
    page = {"body": ""}

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/gateway/list"):
            return httpx.Response(200, json=json.loads((FIX / "05a" / "gateway_list.json").read_text()))
        if req.method == "POST":
            return httpx.Response(200, json=json.loads((FIX / "07" / "apify_run_ok.json").read_text()))
        return httpx.Response(200, json=[{"markdown": page["body"], "fetch": {
            "httpStatusCode": 200, "loadedUrl": "https://example.test/p"}}])

    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handle))
    for i, body in enumerate((PAGE_A, PAGE_B)):
        monkeypatch.setenv("PAGELOG_NOW", f"2026-11-27T0{8 + i}:00:00+00:00")
        page["body"] = body
        receipts = watch.check("demo")
    monkeypatch.setenv("PAGELOG_NOW", NOW)
    gateway.reset()
    return receipts[0]
