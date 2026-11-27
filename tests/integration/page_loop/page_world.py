"""The page-loop world as plain code: the real watch loop, the real alert module, the real
service app and the real verify code. Only the outside is fake: Apify and Telegram (one
`httpx.MockTransport` on the gateway), the scorer, the Box (`MemoryBox`), the clock and the
Sprite Task hold. Nothing here leaves the machine.

It needs no pytest: `patch` is any object with `setattr(obj, name, value)`, `setenv(k, v)` and
`delenv(k, raising=False)` (pytest's `monkeypatch`, or the small `Patch` below). The
conftest and `.claude/skills/verify/verify.py` both use it."""
import hashlib
import json
import os
from pathlib import Path

import httpx

from pagelog.core import config, gateway, secrets, store
from pagelog.watch import scoring

TESTS = Path(__file__).parent.parent.parent
FIX = Path(__file__).parent / "fixtures"
CONNECTIONS = json.loads((TESTS / "fixtures" / "05a" / "gateway_list.json").read_text())
RUN_OK = json.loads((TESTS / "fixtures" / "07" / "apify_run_ok.json").read_text())
CHAT = "CHAT-ID-77001"
CRON_KEY = "cron-secret-for-tests"
FILL = "Every plan includes email support, a shared inbox, usage reports and a monthly invoice. " * 3
PAGE_A = f"# Plans\nPrice: $20 per month\n{FILL}\n"


class Patch:
    """The few monkeypatch calls `World.install` makes, for a caller outside pytest.
    `undo()` puts every attribute and environment variable back, last change first."""

    def __init__(self):
        self._undo = []

    def setattr(self, obj, name, value):
        self._undo.append(lambda o=obj, n=name, v=getattr(obj, name): setattr(o, n, v))
        setattr(obj, name, value)

    def _env(self, k):
        old = os.environ.get(k)
        self._undo.append(lambda: os.environ.__setitem__(k, old) if old is not None
                          else os.environ.pop(k, None))

    def setenv(self, k, v):
        self._env(k)
        os.environ[k] = v

    def delenv(self, k, raising=True):
        self._env(k)
        os.environ.pop(k, None)

    def undo(self):
        while self._undo:
            self._undo.pop()()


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

    def install(self):
        """Home and clock first; then every fake, before any call into pagelog.watch."""
        mp = self.mp
        mp.setenv("PAGELOG_HOME", str(self.home))
        mp.delenv("PAGELOG_SAMPLE_DATA", raising=False)
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
            mp.delenv(name, raising=False)
        mp.setenv("NO_PROXY", "127.0.0.1,localhost")
        self.at("2026-11-27T08:00:00+00:00")
        config.set_value("chat_id", CHAT)
        config.set_value("watch.demo.slug", "demo")
        config.set_value("watch.demo.url", "https://example.test/p")
        secrets.set_hash("cron", hashlib.sha256(CRON_KEY.encode()).hexdigest())
        mp.setattr(gateway, "_urls", None)  # forget the cached connector list; undone with the rest
        mp.setattr(gateway, "TRANSPORT", httpx.MockTransport(self.handle))
        mp.setattr(scoring, "score", self.fake_score)
        mp.setattr(store, "BOX", store.MemoryBox())
        from pagelog.core import interfaces
        from pagelog.core.interfaces import ScanResult
        mp.setattr(interfaces, "scan_run", lambda: ScanResult({}, [], False))
        return self
