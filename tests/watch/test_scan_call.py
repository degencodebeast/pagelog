import json

from conftest import FIX
from pagelog.core import config, interfaces
from pagelog.core.interfaces import ScanResult

BASE = (FIX / "page_base.md").read_text()


def _three_watches():
    for slug in ("b", "c"):
        config.set_value(f"watch.{slug}.slug", slug)
        config.set_value(f"watch.{slug}.url", f"https://example.test/{slug}")


def test_scan_call_once_per_run_and_counts_in_every_receipt(world, monkeypatch):
    _three_watches()
    calls = []

    def fake():
        calls.append(1)
        return ScanResult(counts={"ghp_": 0, "Bearer ": 0}, patterns=["ghp_", "Bearer "], found=False)
    monkeypatch.setattr(interfaces, "scan_run", fake)
    world.page(BASE)
    out = world.run_check(None)
    assert len(calls) == 1 and [r["watch"] for r in out] == ["demo", "b", "c"]
    for r in out:
        assert r["key_scan"] == {"counts": {"ghp_": 0, "Bearer ": 0},
                                 "patterns": ["ghp_", "Bearer "], "found": False}


def test_scan_call_failure_is_one_ledger_line_and_every_watch_is_checked(world, monkeypatch):
    _three_watches()

    def broken():
        raise RuntimeError("secret-value-xyz")
    monkeypatch.setattr(interfaces, "scan_run", broken)
    world.page(BASE)
    out = world.run_check(None)
    assert len(out) == 3 and all(r["key_scan"] is None for r in out)
    lines = [e for e in world.ledger() if e["event"] == "key_scan_failed"]
    assert len(lines) == 1 and lines[0]["what"] == "RuntimeError"
    assert "secret-value-xyz" not in json.dumps(world.ledger())


def test_scan_call_not_built_is_a_ledger_line_not_a_crash(world, monkeypatch):
    def not_built():
        raise NotImplementedError("pagelog.scan.run is not built yet")
    monkeypatch.setattr(interfaces, "scan_run", not_built)
    world.page(BASE)
    r = world.run_check()[0]
    assert r["key_scan"] is None and r["verdict"] == "FIRST COPY"
    assert [e["what"] for e in world.ledger() if e["event"] == "key_scan_failed"] == ["NotImplementedError"]
