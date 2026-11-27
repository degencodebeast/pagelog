"""The alert module with the real check job (ticket 07): one alert, its prefix on the receipt."""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from pagelog.core import config, gateway, store

_spec = importlib.util.spec_from_file_location(
    "watch_world", Path(__file__).parent.parent / "watch" / "conftest.py")
watch_world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch_world)

BASE = (watch_world.FIX / "page_base.md").read_text()
TYPO = BASE.replace("recieve", "receive")


class TelegramWorld(watch_world.World):
    """The 07 test world plus a recorded Telegram connection; alert.send is the real one."""

    def __init__(self, monkeypatch, home):
        super().__init__(monkeypatch, home)
        self.payloads: list[dict] = []
        self.telegram_status = 200

    def handle(self, req: httpx.Request) -> httpx.Response:
        if "/gateway/custom_api/" in req.url.path:
            self.payloads.append(json.loads(req.content))
            if self.telegram_status != 200:
                return httpx.Response(self.telegram_status, text="upstream error")
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": 40 + len(self.payloads), "date": 1764234727}})
        return super().handle(req)


@pytest.fixture
def tw(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.delenv("PAGELOG_NOW", raising=False)
    config.set_value("chat_id", watch_world.CHAT_ID)
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")
    w = TelegramWorld(monkeypatch, tmp_path)
    yield w
    monkeypatch.delenv("PAGELOG_NOW", raising=False)
    gateway.reset()


def _unknown_with_copy(tw):
    tw.page(BASE)
    tw.run_check()
    tw.page(TYPO)
    tw.score_result = None  # the score fails: UNKNOWN, but the copy is saved
    return tw.run_check()[0]


def test_unknown_page_check_with_a_copy_sends_its_prefix(tw):
    r = _unknown_with_copy(tw)
    assert r["verdict"] == "UNKNOWN" and r["kind"] == "page"
    (p,) = tw.payloads
    prefix = r["hashes"]["file_sha256"]["value"][:16]
    hash_line = next(x for x in p["text"].splitlines() if x.startswith("Hash:"))
    assert hash_line == f"Hash: {prefix} (first 16 hex of the copy's SHA-256)"
    assert r["alert"] == {"message_id": 41, "date": 1764234727, "prefix": prefix,
                          "prefix_of": "file_sha256"}
    saved = json.loads(store.read_cache("demo", f"{r['stamp']}.json"))
    assert saved["alert"]["prefix"] == prefix  # the receipt was written, after the send
    events = [e["event"] for e in tw.ledger() if e["event"] in ("alert", "receipt")]
    assert events[-2:] == ["alert", "receipt"]
    assert p["link_preview_options"] == {"is_disabled": True}


def test_failed_send_in_the_job_gives_one_not_sent_line(tw):
    # S3: alert.send is the only writer of alert_not_sent; the job adds none.
    tw.telegram_status = 500
    r = _unknown_with_copy(tw)
    assert r["alert"] is None and len(tw.payloads) == 1
    lines = [e for e in tw.ledger() if e["event"] == "alert_not_sent"]
    assert len(lines) == 1 and lines[0]["receipt_id"] == r["id"]
    assert watch_world.CHAT_ID not in json.dumps(tw.ledger())
