"""Ticket 20b (TC81): a clean 1.0.4 after a flagged 1.0.1 stays silent. The 1.0.1 card is not
sent again, the pin PR stays one, and 1.0.1 stays flagged. A retake variant adds a bad 1.0.2."""
import copy
import json

import pytest

from release_world import TESTPKG, World, synthetic_dist, synthetic_lock, text
from pagelog import release
from pagelog.core import cards, clock, ledger, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, rules

SLUG = "pagelog-test-package"
W = WatchConfig(slug=SLUG, kind="npm", npm_package=SLUG)
README_4 = "# Pagelog test package, harmless\n\nA harmless package for the Pagelog demo.\n"


def _record(*versions):
    """The synthetic record cut to `versions`: 1.0.0 and 1.0.1 as recorded, 1.0.2 a copy of
    the bad 1.0.1, 1.0.4 a copy of 1.0.0 (README wording only)."""
    doc = json.loads(TESTPKG.read_text())
    base = doc["versions"]
    made = {"1.0.0": base["1.0.0"], "1.0.1": base["1.0.1"],
            "1.0.2": {**copy.deepcopy(base["1.0.1"]), "version": "1.0.2", "dist": synthetic_dist("1.0.2")},
            "1.0.4": {**copy.deepcopy(base["1.0.0"]), "version": "1.0.4", "dist": synthetic_dist("1.0.4")}}
    doc["versions"] = {v: made[v] for v in versions}
    doc["time"] = {"created": doc["time"]["created"], **{v: f"2026-11-28T09:{i}0:00.000Z" for i, v in enumerate(versions)}}
    doc["dist-tags"]["latest"] = versions[-1]
    if versions[-1] == "1.0.4":
        doc["readme"] = README_4
    return doc


def _at(monkeypatch, hhmm):
    monkeypatch.setenv("PAGELOG_NOW", f"2026-11-28T{hhmm}:00Z")


def _world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, TESTPKG)
    dep = {SLUG: "^1.0.0"}
    w.demo = {"package.json": json.dumps({"name": "d", "dependencies": dep}, indent=2) + "\n",
              "package-lock.json": json.dumps({"name": "d", "lockfileVersion": 3, "packages": {
                  "": {"name": "d", "dependencies": dep},
                  f"node_modules/{SLUG}": synthetic_lock("1.0.0")}}, indent=2) + "\n"}
    w.runner_out = {n: t.replace('"^1.0.0"', '"1.0.0"') for n, t in w.demo.items()}
    return w


def _state():
    return json.loads(flow._seen_path(SLUG).read_text())


def _receipts():
    return len([p for p in store.cache_dir(SLUG).glob("*.json") if not p.name.endswith(".copy.json")])


def _refs(world):
    return [c for c in world.calls if c.startswith("POST") and c.endswith("/git/refs")]


def _check(world, versions, tags, hhmm, monkeypatch, script=None):
    world.record = _record(*versions)
    world.tags = tags
    world.script = [text(f"{versions[-1]} checked.", 1)] if script is None else script
    _at(monkeypatch, hhmm)
    return release.dispatch(W)


def _receipt_events(*names):
    return [e for e in ledger.read(clock.lagos_day(clock.now())) if e.get("event") in (names or ("receipt",))]


def _clean_take(world, versions, tags, monkeypatch):
    """The 1.0.4 check. Returns the receipt, the world calls it made, and the receipt files it wrote."""
    assert rules.base(_record(*versions), _state()) == "1.0.0"   # the clean base, never a flagged one
    before, n, events = set(store.cache_dir(SLUG).glob("*.json")), len(world.calls), len(_receipt_events("receipt", "receipt_not_written"))
    r = _check(world, versions, tags, "15:40", monkeypatch)
    assert [(e["event"], e["id"]) for e in _receipt_events("receipt", "receipt_not_written")[events:]] == [
        ("receipt", r["id"])]   # one receipt written; a second write attempt would leave a receipt_not_written line
    calls = world.calls[n:]
    new = [p for p in set(store.cache_dir(SLUG).glob("*.json")) - before if not p.name.endswith(".copy.json")]
    print("calls:", calls)
    assert not [c for c in calls if c.startswith("POST") and "/gateway/github/" in c]   # no push, commit, PR, comment
    assert len(new) == 1 and json.loads(new[0].read_bytes())["id"] == r["id"]   # one receipt, this check's
    assert json.loads(new[0].read_bytes())["kind"] == "package"
    return r


def _sent(world):
    return len(world.cards), len(world.alerts), len(world.telegram)


def _flag_and_open_pin_pr(world, monkeypatch):
    assert _check(world, ["1.0.0"], ["v1.0.0"], "09:40", monkeypatch, [])["verdict"] == "IGNORED"
    bad = _check(world, ["1.0.0", "1.0.1"], ["v1.0.0"], "10:40", monkeypatch)
    assert bad["verdict"] == "ALERT" and len(world.cards) == 1
    cid = bad["package"]["card_id"]
    cards.decide(cid, "approved")
    _at(monkeypatch, "10:45")
    assert "PR opened" in release.open_pr(cid)["rule"]
    assert len(world.pulls) == 1 and len(_refs(world)) == 1
    return cid


def test_clean_release_stays_silent(monkeypatch, tmp_path):
    world = _world(monkeypatch, tmp_path)
    cid = _flag_and_open_pin_pr(world, monkeypatch)
    sent, receipts = _sent(world), _receipts()
    r = _clean_take(world, ["1.0.0", "1.0.1", "1.0.4"], ["v1.0.0", "v1.0.1", "v1.0.4"], monkeypatch)
    print("1.0.4 receipt:", r["verdict"], "|", r["rule"], "|", r["package"]["rules_fired"])
    assert (r["verdict"], r["package"]["rules_fired"], r["alert"]) == ("IGNORED", [], None)
    assert _sent(world) == sent                       # no new card, no alert, no Telegram post
    assert len(world.cards) == 1
    assert _receipts() == receipts + 1   # exactly one new receipt
    assert len(world.pulls) == 1 and len(_refs(world)) == 1   # no second PR, no new pin branch
    assert cards.get(cid).state == "done"
    s = _state()
    assert s["target"] == "1.0.4" and s["flagged"] == ["1.0.1"] and s["rules"] == []
    assert s["judged"] == ["1.0.0", "1.0.4"]


def test_clean_release_stays_silent_after_a_bad_retake(monkeypatch, tmp_path):
    world = _world(monkeypatch, tmp_path)
    _flag_and_open_pin_pr(world, monkeypatch)
    retake = _check(world, ["1.0.0", "1.0.1", "1.0.2"], ["v1.0.0"], "12:40", monkeypatch)
    print("1.0.2 receipt:", retake["verdict"], "|", retake["rule"])
    assert _state()["flagged"] == ["1.0.1", "1.0.2"]
    sent, receipts = _sent(world), _receipts()
    pulls, refs = len(world.pulls), len(_refs(world))
    r = _clean_take(world, ["1.0.0", "1.0.1", "1.0.2", "1.0.4"], ["v1.0.0", "v1.0.4"], monkeypatch)
    print("1.0.4 receipt (after retake):", r["verdict"], "|", r["rule"], "|", r["package"]["rules_fired"])
    assert (r["verdict"], r["package"]["rules_fired"], r["alert"]) == ("IGNORED", [], None)
    assert _sent(world) == sent
    assert _receipts() == receipts + 1
    assert (len(world.pulls), len(_refs(world))) == (pulls, refs)
    s = _state()
    assert s["target"] == "1.0.4" and s["flagged"] == ["1.0.1", "1.0.2"] and s["rules"] == []
    assert s["judged"] == ["1.0.0", "1.0.4"]
