"""TC61, TC22: the page loop sends npm watches to the release flow; page watches are unchanged."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "release"))

from release_world import REPLAY, World, axios_script  # noqa: E402
from pagelog import cli, watch  # noqa: E402
from pagelog.core import config, interfaces  # noqa: E402
from pagelog.core.interfaces import BudgetExhausted, ScanResult  # noqa: E402


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    w.script = axios_script()
    monkeypatch.setattr(interfaces, "scan_run", lambda: ScanResult({}, [], False))
    config.set_value("chat_id", "TEST-CHAT-ID-0000")
    config.set_value("watch.axios.slug", "axios")
    config.set_value("watch.axios.kind", "npm")
    config.set_value("watch.axios.npm_package", "axios")
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")
    return w


def test_npm_watch_goes_to_dispatch_with_the_replay_and_gives_the_package_receipt(world):
    out = watch.check("axios", str(REPLAY))
    assert [(r["watch"], r["kind"], r["verdict"], r["replay"]) for r in out] == [
        ("axios", "package", "ALERT", True)]
    assert out[0]["package"]["rules_fired"] == [
        "new_dependency", "no_matching_tag", "trusted_publisher_dropped"]


def test_check_command_runs_the_release_flow(world, capsys):
    assert cli.main(["check", "--watch", "axios", "--replay", str(REPLAY)]) == 0
    r = json.loads(capsys.readouterr().out)[0]
    assert r["kind"] == "package" and r["verdict"] == "ALERT" and r["replay"] is True


def test_page_watch_never_goes_to_dispatch(world, monkeypatch):
    calls = []
    monkeypatch.setattr(interfaces, "release_dispatch", lambda w, r=None: calls.append(w.slug))
    out = watch.check("demo", str(REPLAY))
    assert [r["kind"] for r in out] == ["page"] and calls == []


def test_dispatch_error_for_one_npm_watch_does_not_stop_a_page_watch(world, monkeypatch):
    def boom(w, replay=None):
        raise RuntimeError("bad record")
    monkeypatch.setattr(interfaces, "release_dispatch", boom)
    out = watch.check(None, str(REPLAY))
    by = {r["watch"]: r for r in out}
    assert by["axios"]["verdict"] == "UNKNOWN" and "RuntimeError" in by["axios"]["rule"]
    assert by["demo"]["kind"] == "page"


def test_budget_exhausted_in_dispatch_stops_the_job(world, monkeypatch):
    def broke(w, replay=None):
        raise BudgetExhausted("2026-11-29")
    monkeypatch.setattr(interfaces, "release_dispatch", broke)
    out = watch.check(None, str(REPLAY))
    assert out == []  # axios comes first and stops the job: demo never runs


def _alert_line(slug, stamp):
    return {"event": "alert", "receipt_id": f"{slug}/{stamp}", "verdict": "ALERT"}


def test_g32_dispatch_sends_then_raises_gives_one_alert_and_a_check_failed_line(world, monkeypatch):
    from pagelog.core import clock, ledger

    def send_then_raise(w, replay=None):
        interfaces.alert_send({"watch": w.slug})  # the alert goes out through the module
        ledger.append(_alert_line(w.slug, "20261128T094000Z"))
        raise RuntimeError("after the send")
    sends = []
    monkeypatch.setattr(interfaces, "alert_send", lambda r: sends.append(r) or {})
    monkeypatch.setattr(interfaces, "release_dispatch", send_then_raise)
    out = watch.check("axios", str(REPLAY))
    assert out == [] and len(sends) == 1
    lines = ledger.read(clock.lagos_day())
    assert [e for e in lines if e["event"] == "check_failed" and e["watch"] == "axios"]


def test_g32_an_earlier_runs_alert_does_not_hide_the_fallback_alert(world, monkeypatch):
    from pagelog.core import ledger

    ledger.append(_alert_line("axios", "20261127T000000Z"))  # an earlier run
    def raise_early(w, replay=None):
        raise RuntimeError("before any send")
    monkeypatch.setattr(interfaces, "release_dispatch", raise_early)
    out = watch.check("axios", str(REPLAY))
    assert [r["verdict"] for r in out] == ["UNKNOWN"] and len(world.alerts) == 1


def test_g32_a_send_after_midnight_lagos_still_counts(world, monkeypatch):
    from pagelog.core import ledger

    def send_after_midnight(w, replay=None):
        monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T23:30:00Z")  # 00:30 Lagos, next day
        ledger.append(_alert_line(w.slug, "20261128T233000Z"))
        raise RuntimeError("after the send")
    monkeypatch.setattr(interfaces, "release_dispatch", send_after_midnight)
    assert watch.check("axios", str(REPLAY)) == [] and world.alerts == []
    day2 = ledger.read("2026-11-29")
    assert [e for e in day2 if e["event"] == "check_failed" and e["watch"] == "axios"]


def _cut_off_ledger_line():
    from pagelog.core import home
    with open(home() / "ledger.jsonl", "a") as fh:
        fh.write('{"utc": "2026-11-28T09:00:00+00:00", "day": "2026-11-28", "event": "al\n')


def test_a_cut_off_ledger_line_does_not_stop_a_page_watch(world, monkeypatch):
    config.set_value("watch.demo.url", "")  # a page that cannot be fetched gives UNKNOWN
    monkeypatch.setattr(interfaces, "release_dispatch", lambda w, replay=None: None)
    _cut_off_ledger_line()
    out = watch.check("demo", None)
    assert [r["verdict"] for r in out] == ["UNKNOWN"]


def test_npm_raise_with_an_unreadable_ledger_sends_the_may_repeat_alert_and_writes_check_failed(world, monkeypatch):
    def boom(w, replay=None):
        raise RuntimeError("bad")
    monkeypatch.setattr(interfaces, "release_dispatch", boom)
    _cut_off_ledger_line()
    out = watch.check("axios", str(REPLAY))
    assert [r["verdict"] for r in out] == ["UNKNOWN"]       # Q-07d-2 B: one alert, may repeat
    assert len(world.alerts) == 1 and "may repeat an earlier alert" in world.alerts[0]["rule"]


def test_failed_npm_replay_receipt_says_replay_true(world, monkeypatch):
    def boom(w, replay=None):
        raise RuntimeError("missing file")
    monkeypatch.setattr(interfaces, "release_dispatch", boom)
    out = watch.check("axios", "/no/such/file.json")
    assert out[0]["verdict"] == "UNKNOWN" and out[0]["replay"] is True
