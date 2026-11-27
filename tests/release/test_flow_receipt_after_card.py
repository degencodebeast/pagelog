"""13h (Q-13g-12): a card that went out always leaves its receipt, even if the state write fails."""
import json

import pytest

from release_world import TESTPKG, World, axios_script
from pagelog import release
from pagelog.core import clock, ledger, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")


def _fail(*a, **k):
    raise FileNotFoundError("/secret/path/state.tmp")


def test_receipt_after_card_when_the_state_write_fails(world, monkeypatch):
    monkeypatch.setattr(flow, "_mark_seen", _fail)
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert len(world.cards) == 1, f"cards: {len(world.cards)}"
    receipts = store.list_receipts(10)
    assert len(receipts) == 1, f"receipts: {len(receipts)}"
    assert receipts[0]["id"] == r["id"] and r["verdict"] == "ALERT"
    lines = [e for e in ledger.read(clock.lagos_day()) if e.get("event") == "release_state_not_saved"]
    assert len(lines) == 1
    assert lines[0]["watch"] == "axios" and lines[0]["what"] == "FileNotFoundError"
    assert "secret" not in json.dumps(lines[0])


def test_a_lock_file_error_takes_the_same_path(world, monkeypatch):
    real = flow._mark_seen

    def locked():
        raise PermissionError("no lock")

    def mark_with_a_broken_lock(*a, **k):   # only the state write loses the lock
        with monkeypatch.context() as m:
            m.setattr(ledger, "_locked", locked)
            return real(*a, **k)
    monkeypatch.setattr(flow, "_mark_seen", mark_with_a_broken_lock)
    world.script = axios_script()
    release.dispatch(AXIOS)
    assert len(world.cards) == 1 and len(store.list_receipts(10)) == 1
    lines = [e for e in ledger.read(clock.lagos_day()) if e.get("event") == "release_state_not_saved"]
    assert [e["what"] for e in lines] == ["PermissionError"]


def test_a_state_write_that_fails_before_any_card_still_raises(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path, TESTPKG)
    doc = json.loads(TESTPKG.read_text())
    doc["dist-tags"]["latest"] = "1.0.0"
    world.record = doc
    world.tags = ["v1.0.0", "v1.0.1"]
    monkeypatch.setattr(flow, "_mark_seen", _fail)
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    with pytest.raises(FileNotFoundError):
        release.dispatch(w)
    assert not world.cards


def test_a_receipt_is_written_even_when_the_ledger_line_also_fails(world, monkeypatch):
    real = ledger.append

    def append(event):
        if event.get("event") == "release_state_not_saved":
            raise PermissionError("ledger closed")
        return real(event)
    monkeypatch.setattr(flow, "_mark_seen", _fail)
    monkeypatch.setattr(ledger, "append", append)
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert len(world.cards) == 1, f"cards: {len(world.cards)}"
    receipts = store.list_receipts(10)
    assert len(receipts) == 1, f"receipts: {len(receipts)}"
    assert receipts[0]["id"] == r["id"]


def test_dispatch_returns_when_the_ledger_breaks_after_the_card(world, monkeypatch):
    real = world.fix_card
    broken = []

    def fix_card(investigation):
        sent = real(investigation)
        broken.append(True)   # the card is out: from here every ledger append fails
        return sent
    monkeypatch.setattr("pagelog.core.interfaces.alert_fix_card", fix_card)

    def append(event):
        raise PermissionError("ledger closed")
    real_append = ledger.append
    monkeypatch.setattr(ledger, "append", lambda e: append(e) if broken else real_append(e))
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert len(world.cards) == 1
    assert [x["id"] for x in store.list_receipts(10)] == [r["id"]]
