import json

from watch_helpers import FIX
from pagelog.core import config, interfaces
from pagelog.core.interfaces import BudgetExhausted, ScanResult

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


REAL_SCAN = interfaces.scan_run   # the forward to pagelog.scan.run, before the fixture replaces it


def test_check_through_the_real_scan_forward(world, monkeypatch, tmp_path):
    home = tmp_path / "fakehome"
    home.mkdir()
    (home / ".netrc").write_text("machine x login y password ghp_" + "A" * 36 + "\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(interfaces, "scan_run", REAL_SCAN)
    _three_watches()
    world.page(BASE)
    out = world.run_check(None)
    ks = out[0]["key_scan"]
    assert ks["found"] is True and ks["patterns"] == ["ghp_"] and ks["counts"]["login:netrc"] == 1
    assert all(r["key_scan"] == ks for r in out)
    assert "AAAA" not in json.dumps(out) + json.dumps(world.ledger())
    assert not [e for e in world.ledger() if e["event"] in ("key_scan_failed", "receipt_not_written")]


def test_no_scan_when_every_selected_watch_is_npm(world, monkeypatch):
    calls = []
    monkeypatch.setattr(interfaces, "scan_run", lambda: calls.append(1))

    def stop(w, replay=None):  # a stub that ends the job with no receipt
        raise BudgetExhausted("2026-11-29")
    monkeypatch.setattr(interfaces, "release_dispatch", stop)
    config.set_value("watch.axios.slug", "axios")
    config.set_value("watch.axios.kind", "npm")
    assert world.run_check("axios") == [] and not calls
    assert not [e for e in world.ledger() if e["event"] == "key_scan_failed"]
