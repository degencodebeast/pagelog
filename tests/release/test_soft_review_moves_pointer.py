"""Ticket 13i (TC85, Q-20b-4 (A)): a SOFT-only REVIEW is never sent at once, and the check still
moves the release pointer, so the REVIEW shows once (one REVIEW receipt line for the 19:00
summary). The alert_send fake has the gate of alert.send: it refuses a REVIEW."""
import copy
import json

import pytest

from release_world import DEMO, TESTPKG, World, synthetic_dist, synthetic_lock, text
from pagelog import release
from pagelog.core import clock, config, ledger
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, rules

SLUG = "pagelog-test-package"
W = WatchConfig(slug=SLUG, kind="npm", npm_package=SLUG)
STAGE = "0.0.0-stage"
TAKEN = "github:attacker1/pagelog-test-package"


def _doc(*versions, drop=(), moved=()):
    """The synthetic record cut to `versions`. 1.0.1 and 1.0.5 are the bad 1.0.1; every other
    version is a copy of the clean 1.0.0. `drop`: versions with no repository; `moved`:
    versions whose repository names another owner."""
    doc = json.loads(TESTPKG.read_text())
    base = doc["versions"]
    made = {v: {**copy.deepcopy(base["1.0.1" if v in ("1.0.1", "1.0.5") else "1.0.0"]), "version": v,
                "dist": synthetic_dist(v)} for v in versions}
    for v in drop:
        del made[v]["repository"]
    for v in moved:
        made[v]["repository"] = TAKEN
    doc["versions"] = made
    doc["time"] = {"created": doc["time"]["created"],
                   **{v: f"2026-11-28T08:{i:02d}:00.000Z" for i, v in enumerate(versions)}}
    doc["dist-tags"]["latest"] = versions[-1]
    return doc


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, TESTPKG)
    dep = {SLUG: "^1.0.0"}
    w.demo = {"package.json": json.dumps({"name": "d", "dependencies": dep}, indent=2) + "\n",
              "package-lock.json": json.dumps({"name": "d", "lockfileVersion": 3, "packages": {
                  "": {"name": "d", "dependencies": dep},
                  f"node_modules/{SLUG}": synthetic_lock("1.0.0")}}, indent=2) + "\n"}
    w.runner_out = {n: t.replace('"^1.0.0"', '"1.0.0"') for n, t in w.demo.items()}
    config.set_value("demo_repo", DEMO)
    return w


def _check(world, monkeypatch, hhmm, doc, tags, script=None):
    world.record, world.tags = doc, tags + ["v1.0.2"]   # the tag rule stays quiet
    world.script = [text(f"{doc['dist-tags']['latest']} checked.", 1)] if script is None else script
    monkeypatch.setenv("PAGELOG_NOW", f"2026-11-28T{hhmm}:00Z")
    return release.dispatch(W)


def _state():
    p = flow._seen_path(SLUG)
    return json.loads(p.read_text()) if p.exists() else {}   # {}: no check marked the pointer


def _reviews():
    """The REVIEW receipt lines the 19:00 summary reads."""
    return [e for e in ledger.read(clock.lagos_day(clock.now()))
            if e.get("event") == "receipt" and e.get("verdict") == "REVIEW"]


def _sent(world):
    return len(world.alerts), len(world.cards), len(world.telegram)


def _review_once(world, monkeypatch, doc, tags, rule, then="NO CHANGE"):
    """One REVIEW with no send; the pointer moves; the same record again gives `then`, silent."""
    sent = _sent(world)
    r = _check(world, monkeypatch, "10:40", doc, tags)
    print("review:", r["verdict"], "|", r["rule"], "| alert", r["alert"], "| state", _state())
    assert (r["verdict"], r["rule"], r["alert"]) == ("REVIEW", rule, None)
    assert _sent(world) == sent                       # no alert, no card, no Telegram post
    assert _state().get("target") == doc["dist-tags"]["latest"]
    assert _state()["versions"] == rules.releases(doc)   # the pointer moved
    again = _check(world, monkeypatch, "11:40", doc, tags)
    print("again:", again["verdict"], "|", again["rule"], "| alert", again["alert"])
    assert (again["verdict"], again["alert"]) == (then, None)   # Q-13i-1: the seen rule's verdict
    assert _sent(world) == sent
    assert len(_reviews()) == 1                       # the summary shows the REVIEW once
    return again


def test_placeholder_removed_gives_one_review_then_a_clean_and_a_bad_release_go_on(world, monkeypatch):
    tags = ["v1.0.0", "v1.0.4", "v1.0.5"]
    first = _check(world, monkeypatch, "09:40", _doc(STAGE, "1.0.0"), tags, [])
    assert first["verdict"] == "IGNORED"
    _review_once(world, monkeypatch, _doc("1.0.0"), tags, f"version removed: {STAGE}")
    sent = _sent(world)
    clean = _check(world, monkeypatch, "12:40", _doc("1.0.0", "1.0.4"), tags)
    print("clean:", clean["verdict"], "|", clean["rule"])
    assert (clean["verdict"], clean["package"]["rules_fired"], clean["alert"]) == ("IGNORED", [], None)
    assert _sent(world) == sent
    assert _state()["target"] == "1.0.4"
    world.runner_out = {n: t.replace('"^1.0.0"', '"1.0.4"').replace('"version": "1.0.0"', '"version": "1.0.4"')
                        .replace("-1.0.0", "-1.0.4")
                        for n, t in world.demo.items()}   # the pin goes to the clean 1.0.4
    bad =_check(world, monkeypatch, "13:40", _doc("1.0.0", "1.0.4", "1.0.5"), tags)
    print("bad:", bad["verdict"], "|", bad["rule"], "| card", bad["package"]["card_id"])
    assert bad["verdict"] == "ALERT" and bad["package"]["card_id"] and len(world.cards) == sent[1] + 1
    assert bad["alert"]["message_id"] == 4242
    assert len(_reviews()) == 1


def test_repository_dropped_gives_one_review_then_moves_on(world, monkeypatch):
    tags = ["v1.0.0", "v1.0.2"]
    assert _check(world, monkeypatch, "09:40", _doc("1.0.0"), tags, [])["verdict"] == "IGNORED"
    _review_once(world, monkeypatch, _doc("1.0.0", "1.0.2", drop=("1.0.2",)), tags,
                 "repository dropped: 1.0.2")


def test_a_review_level_takeover_gives_one_review_then_moves_on(world, monkeypatch):
    monkeypatch.setattr(rules, "TAKEOVER_LEVEL", "REVIEW")
    doc = _doc("1.0.0", "1.0.2", "1.0.3", "1.0.4", moved=("1.0.3", "1.0.4"))
    again = _review_once(world, monkeypatch, doc, [f"v1.0.{i}" for i in range(5)],
                         "repository takeover: 1.0.4", then="UNKNOWN")   # Q-13i-2 (A)
    assert again["rule"].startswith("no clean judged version to compare with")
    assert (_state()["judged"], _state()["flagged"]) == ([], ["1.0.4"])   # the takeover judges nothing


def test_an_alert_on_the_soft_path_still_sends_and_marks(world, monkeypatch):
    """A removed version that was flagged before gives ALERT: one plain alert, then the pointer moves."""
    tags = ["v1.0.0", "v1.0.4"]
    assert _check(world, monkeypatch, "09:40", _doc("1.0.0"), tags, [])["verdict"] == "IGNORED"
    assert _check(world, monkeypatch, "10:40", _doc("1.0.0", "1.0.1"), tags)["verdict"] == "ALERT"
    assert "1.0.1" in _state()["flagged"]
    alerts = len(world.alerts)
    r = _check(world, monkeypatch, "11:40", _doc("1.0.0", "1.0.4"), tags)
    print("removed flagged:", r["verdict"], "|", r["rule"], "| alert", r["alert"])
    assert (r["verdict"], r["rule"]) == ("ALERT", "version removed: 1.0.1")
    assert r["alert"]["message_id"] == 77 and len(world.alerts) == alerts + 1
    assert _state()["versions"] == ["1.0.0", "1.0.4"]


def test_a_failed_alert_on_the_soft_path_does_not_move_the_pointer(world, monkeypatch):
    from pagelog.core import interfaces
    from pagelog.core.interfaces import GatewayError
    tags = ["v1.0.0", "v1.0.4"]
    _check(world, monkeypatch, "09:40", _doc("1.0.0"), tags, [])
    _check(world, monkeypatch, "10:40", _doc("1.0.0", "1.0.1"), tags)
    before = _state()

    def fail(r):
        raise GatewayError("send failed")
    monkeypatch.setattr(interfaces, "alert_send", fail)
    r = _check(world, monkeypatch, "11:40", _doc("1.0.0", "1.0.4"), tags)
    assert (r["verdict"], r["alert"]) == ("ALERT", None)
    assert _state() == before


# ---------- Q-13i-3: the REVIEW moves the pointer only after a written receipt, at a live check ----------

def _placeholder_seen(world, monkeypatch):
    tags = ["v1.0.0"]
    assert _check(world, monkeypatch, "09:40", _doc(STAGE, "1.0.0"), tags, [])["verdict"] == "IGNORED"
    return tags, _state()


def test_a_review_whose_receipt_is_not_written_does_not_move_the_pointer(world, monkeypatch):
    from pagelog.core import store
    from pagelog.core.interfaces import GatewayError
    tags, before = _placeholder_seen(world, monkeypatch)
    sent = _sent(world)
    real = store.save_receipt

    def fail(*a, **k):
        raise GatewayError("box write failed")
    monkeypatch.setattr(store, "save_receipt", fail)
    r = _check(world, monkeypatch, "10:40", _doc("1.0.0"), tags)
    assert r["verdict"] == "REVIEW" and _state() == before and _sent(world) == sent
    assert [e["id"] for e in ledger.read(clock.lagos_day(clock.now()))
            if e.get("event") == "receipt_not_written"] == [r["id"]]
    monkeypatch.setattr(store, "save_receipt", real)
    again = _check(world, monkeypatch, "11:40", _doc("1.0.0"), tags)
    assert (again["verdict"], again["alert"]) == ("REVIEW", None) and _sent(world) == sent
    assert _state()["versions"] == ["1.0.0"]          # written this time: the pointer moves


def test_a_review_with_the_tag_read_refused_does_not_move_the_pointer(world, monkeypatch):
    tags, before = _placeholder_seen(world, monkeypatch)
    sent = _sent(world)
    world.refuse[r"/tags"] = '{"error": "refused"}'
    r = _check(world, monkeypatch, "10:40", _doc("1.0.0"), tags)
    print("tags refused:", r["verdict"], "|", r["rule"], "| tags", r["tags"])
    assert r["verdict"] == "REVIEW" and r["tags"] is None
    assert _state() == before and _sent(world) == sent


def test_a_replay_of_the_review_record_does_not_move_the_pointer(world, monkeypatch, tmp_path):
    tags, before = _placeholder_seen(world, monkeypatch)
    sent = _sent(world)
    doc = _doc("1.0.0", "1.0.2", drop=("1.0.2",))   # a first-check drop: REVIEW with no state read
    saved = tmp_path / "record.json"
    saved.write_text(json.dumps(doc))
    world.record, world.tags = doc, tags + ["v1.0.2"]   # the tag rule stays quiet
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    r = release.dispatch(W, replay=str(saved))
    print("replay:", r["verdict"], "|", r["rule"], "| replay", r["replay"])
    assert (r["verdict"], r["rule"], r["replay"], r["alert"]) == (
        "REVIEW", "repository dropped: 1.0.2", True, None)
    assert _state() == before and _sent(world) == sent


def test_a_replay_of_the_removed_placeholder_gives_ignored_and_does_not_move_the_pointer(
        world, monkeypatch, tmp_path):
    tags, before = _placeholder_seen(world, monkeypatch)
    sent = _sent(world)
    saved = tmp_path / "record.json"
    saved.write_text(json.dumps(_doc("1.0.0")))
    world.record, world.tags = _doc("1.0.0"), tags
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    r = release.dispatch(W, replay=str(saved))
    print("replay placeholder:", r["verdict"], "|", r["rule"], "| replay", r["replay"])
    assert (r["verdict"], r["replay"], r["alert"]) == ("IGNORED", True, None)   # a replay reads no state
    assert _state() == before and _sent(world) == sent
