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
    assert out == []  # axios comes first and stops the job: demo and zeta never run
