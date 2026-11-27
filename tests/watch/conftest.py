import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from pagelog.core import clock, config, gateway, store
from pagelog.core.interfaces import ScanResult
from pagelog.watch import scoring

_spec = importlib.util.spec_from_file_location("watch_helpers", Path(__file__).parent / "watch_helpers.py")
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
CHAT_ID, FIX = _helpers.CHAT_ID, _helpers.FIX

CONNECTIONS = json.loads((Path(__file__).parent.parent / "fixtures" / "05a" / "gateway_list.json").read_text())
RUN_OK = json.loads((FIX / "apify_run_ok.json").read_text())


class World:
    """Fake transport (S1), in-memory Box (S2), fixed clock (S3), fake scorer (S4)."""

    def __init__(self, monkeypatch, home):
        self.home = home
        self.t = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)
        self.run = RUN_OK
        self.item = {"markdown": "", "fetch": {"httpStatusCode": 200}}
        self.apify_calls = 0
        self.apify_403: str | None = None
        self.reads: list | None = None      # per dataset read: an items list, or an int status
        self.requests: list[tuple[str, str]] = []
        self.score_result = 0
        self.score_calls: list[dict] = []
        self.alerts: list[dict] = []
        gateway.reset()
        monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(self.handle))
        monkeypatch.setattr(scoring, "score", self.fake_score)
        monkeypatch.setattr(store, "BOX", store.MemoryBox())

    def handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json=CONNECTIONS)
        if "/gateway/apify/" in path:
            self.apify_calls += 1
            self.requests.append((req.method, str(req.url)))
            if self.apify_403:
                return httpx.Response(403, text=self.apify_403)
            if req.method == "POST":
                return httpx.Response(200, json=self.run)
            if self.reads is not None:
                r = self.reads.pop(0)
                return httpx.Response(r, text="endpoint is not in allowed list") if isinstance(r, int) \
                    else httpx.Response(200, json=r)
            return httpx.Response(200, json=[self.item])
        return httpx.Response(500, text="unexpected call")

    def fake_score(self, change):
        self.score_calls.append(change)
        if self.score_result is None:
            return {"score": None, "reason": None, "requested_model": "m", "model": None,
                    "provider": None, "usage": None, "cost_usd": 0.001,
                    "error": "scorer timeout (no retry)", "refusal": None}
        return {"score": self.score_result, "reason": "fake", "requested_model": "m",
                "model": "fake", "provider": "fake", "usage": None, "cost_usd": 0.00005,
                "error": None, "refusal": None}

    def page(self, body: str):
        self.item = {"markdown": body, "fetch": {"httpStatusCode": 200, "loadedUrl": "https://example.test/p"}}

    def run_check(self, watch="demo", replay=None):
        from pagelog import watch as w
        self.t += timedelta(minutes=10)
        import os
        os.environ["PAGELOG_NOW"] = self.t.isoformat()
        return w.check(watch, replay)

    def ledger(self):
        from pagelog.core import ledger
        return ledger.read(clock.lagos_day())


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.delenv("PAGELOG_NOW", raising=False)
    config.set_value("chat_id", CHAT_ID)
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")
    w = World(monkeypatch, tmp_path)
    from pagelog.core import interfaces

    def alert_send(rcpt):
        w.alerts.append(rcpt)
        h = (rcpt["hashes"] or {}).get("file_sha256")
        return {"message_id": 7, "date": 1795000000,
                "prefix": h["value"][:16] if h else None, "prefix_of": "file_sha256" if h else None}
    monkeypatch.setattr(interfaces, "alert_send", alert_send)
    monkeypatch.setattr(interfaces, "scan_run", lambda: ScanResult({}, [], False))  # no real scan
    yield w
    assert not any("actor-runs" in u for _, u in w.requests)   # TC88: never an actor-runs call
    monkeypatch.delenv("PAGELOG_NOW", raising=False)
    gateway.reset()
