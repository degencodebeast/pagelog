"""One page-loop world for the integration tests: the real watch loop, the real alert module,
the real service app and the real verify code. Only the outside is fake: Apify and Telegram
(one `httpx.MockTransport` on the gateway), the scorer, the Box (`MemoryBox`), the clock and
the Sprite Task hold. Nothing here leaves the machine."""
import hashlib
import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from pagelog.core import clock, config, gateway, secrets, store
from pagelog.service import app as service_app
from pagelog.service import jobs
from pagelog.watch import scoring

TESTS = Path(__file__).parent.parent.parent
FIX = Path(__file__).parent / "fixtures"
CONNECTIONS = json.loads((TESTS / "fixtures" / "05a" / "gateway_list.json").read_text())
RUN_OK = json.loads((TESTS / "fixtures" / "07" / "apify_run_ok.json").read_text())
CHAT = "CHAT-ID-77001"
CRON_KEY = "cron-secret-for-tests"
FILL = "Every plan includes email support, a shared inbox, usage reports and a monthly invoice. " * 3
PAGE_A = f"# Plans\nPrice: $20 per month\n{FILL}\n"


class World:
    def __init__(self, monkeypatch, home):
        self.mp, self.home = monkeypatch, home
        self.apify_bodies = {"static": PAGE_A, "rendered": None}  # rendered None: same as static
        self.apify_payloads: list[dict] = []
        self.telegram: list[dict] = []     # every sendMessage payload, in order
        self.score_calls: list[dict] = []
        self.score = 2
        self.next_id = 100

    def handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json=CONNECTIONS)
        if "/gateway/apify/" in path:
            if req.method == "POST":
                self.apify_payloads.append(json.loads(req.content))
                return httpx.Response(200, json=RUN_OK)
            rendered = self.apify_payloads[-1].get("wait") and self.apify_bodies["rendered"]
            body = rendered or self.apify_bodies["static"]
            return httpx.Response(200, json=[{"markdown": body, "fetch": {
                "httpStatusCode": 200, "loadedUrl": "https://example.test/p"}}])
        if "/gateway/custom_api/" in path and path.endswith("/sendMessage"):
            self.telegram.append(json.loads(req.content))
            self.next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": self.next_id, "date": 1795000000, "chat": {"id": 1}}})
        return httpx.Response(500, text="unexpected call")

    def fake_score(self, change):
        self.score_calls.append(change)
        return {"score": self.score, "reason": "fake", "requested_model": "m", "model": "fake",
                "provider": "fake", "usage": None, "cost_usd": 0.00005, "error": None,
                "refusal": None}

    def at(self, utc: str):
        self.mp.setenv("PAGELOG_NOW", utc)

    def page(self, body: str):
        self.apify_bodies["static"] = body

    def messages(self) -> list[str]:
        return [p["text"] for p in self.telegram]

    def ledger(self, day: str = "2026-11-27") -> list[dict]:
        from pagelog.core import ledger
        return ledger.read(day)

    def check(self, slug="demo"):
        from pagelog import watch
        return watch.check(slug)


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.delenv("PAGELOG_SAMPLE_DATA", raising=False)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    config.set_value("chat_id", CHAT)
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")
    secrets.set_hash("cron", hashlib.sha256(CRON_KEY.encode()).hexdigest())
    w = World(monkeypatch, tmp_path)
    w.at("2026-11-27T08:00:00+00:00")
    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(w.handle))
    monkeypatch.setattr(scoring, "score", w.fake_score)
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    from pagelog.core import interfaces
    from pagelog.core.interfaces import ScanResult
    monkeypatch.setattr(interfaces, "scan_run", lambda: ScanResult({}, [], False))
    service_app.LIMITS = service_app.Limits()
    yield w
    gateway.reset()


@pytest.fixture
def client(world):
    return TestClient(service_app.app)


@pytest.fixture
def cron_runs_check(world, monkeypatch):
    """`/cron` runs inline; the child job is the real `pagelog` command code in this process,
    not a process. The Task hold is a recorder."""
    from pagelog import cli
    seen = {"holds": [], "exit": []}
    monkeypatch.setattr(jobs, "IN_THREAD", False)
    monkeypatch.setattr(jobs, "_STOPPING", jobs.threading.Event())
    monkeypatch.setattr(jobs, "HOLD", lambda name: seen["holds"].append(name))
    monkeypatch.setattr(jobs, "BEAT", lambda name, stop: None)
    monkeypatch.setattr(jobs, "RELEASE", lambda name: None)
    monkeypatch.setattr(jobs, "SPAWN", lambda args: args)
    monkeypatch.setattr(jobs, "WAIT", lambda args: seen["exit"].append(cli.main(args)) or seen["exit"][-1])
    return seen
