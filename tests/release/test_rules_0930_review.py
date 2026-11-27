"""Ticket 13d review findings (Opus review on 39d8244) and the controller additions folded in:
B1 seen hides a new non-latest bad release, B2 a pin target this check flagged, SF a second
card for one target, no clean base cases A and B, Q-13d-11 (re-check compares the verdict and
the good pin target), Q-13d-12 (the release page reads the same base as the tag rule).

Records: the labelled axios replay (`axios_replay.json`) and the labelled synthetic test
package record, edited in memory per test.
"""
import json

import pytest

from release_world import DEMO, REPLAY, TESTPKG, axios_script, text
from pagelog import release
from pagelog.core import config, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, rules, urls
from pagelog.verify import recheck

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
TESTPKG_W = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
NO_CLEAN = "no clean judged version to compare with"


@pytest.fixture
def demo(world):
    config.set_value("demo_repo", DEMO)
    return world


def _recheck(r):
    return recheck(store.read_cache(r["watch"], r["copy_filename"]), None, r)


def _state(watch, state):
    p = flow._seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state))
    return p


def _axios():
    return json.loads(REPLAY.read_text())


def _copy(doc, src, version, **extra_deps):
    m = json.loads(json.dumps(doc["versions"][src]))
    m["version"] = version
    m.setdefault("dependencies", {}).update(extra_deps)
    doc["versions"][version] = m
    return m


def _at(monkeypatch, hhmm):
    monkeypatch.setenv("PAGELOG_NOW", f"2026-11-28T{hhmm}:00Z")


# ---------- B1: a new non-latest bad release is never "seen" ----------

def test_b1_a_new_prerelease_with_the_same_rules_is_told_once(demo, monkeypatch):
    world = demo
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "ALERT" and len(world.cards) == 1
    doc = _axios()
    _copy(doc, "1.14.1", "1.15.0-beta.1", **{"evil-dep": "1.0.0"})   # latest stays 1.14.1
    world.record = doc
    _at(monkeypatch, "10:40")
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and r["package"]["bad"] == "1.15.0-beta.1"
    assert len(world.cards) == 2 and _recheck(r)["result"] == "PASS"
    _at(monkeypatch, "11:40")
    assert release.dispatch(AXIOS)["verdict"] == "NO CHANGE" and len(world.cards) == 2


# ---------- B2: a version this check flagged is never the pin target ----------

def test_b2_good_is_never_a_version_this_check_flagged(demo):
    world = demo
    doc = _axios()
    for v in ("1.14.1", "1.14.2", "1.14.3"):
        m = _copy(doc, "1.14.0", v)
        m["_npmUser"].pop("trustedPublisher")
        m["dist"].pop("attestations")
    doc["versions"]["1.14.3"]["dependencies"]["evil"] = "1.0.0"
    doc["dist-tags"]["latest"] = "1.14.3"
    world.record = doc
    world.tags = ["v1.13.5", "v1.13.6", "v1.14.0", "v1.14.1", "v1.14.2", "v1.14.3"]
    _state("axios", {"target": "1.14.0", "rules": [], "flagged": [],
                     "versions": ["1.13.5", "1.13.6", "1.14.0"], "judged": ["1.13.5", "1.13.6", "1.14.0"]})
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["package"]["bad"] == "1.14.3" and r["package"]["good"] == "1.14.0"
    assert _recheck(r)["result"] == "PASS"


# ---------- SF: one card per target across a walk and a check without one ----------

def test_sf_no_second_card_for_a_target_after_a_walk(demo, monkeypatch):
    world = demo
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "ALERT"
    doc = _axios()
    _copy(doc, "1.14.0", "1.15.0-beta.1", **{"evil-dep": "1.0.0"})   # trusted publisher kept
    world.record = doc
    world.tags = world.tags + ["v1.15.0-beta.1"]
    _at(monkeypatch, "10:40")
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "ALERT" and len(world.cards) == 2
    _at(monkeypatch, "11:40")
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "NO CHANGE" and len(world.cards) == 2


# ---------- no clean base: cases A and B ----------

def _testpkg_with_102(drop_100=False):
    doc = json.loads(TESTPKG.read_text())
    _copy(doc, "1.0.1", "1.0.2")          # keeps ms@2.1.3, which the flagged 1.0.1 added
    doc["dist-tags"]["latest"] = "1.0.2"
    if drop_100:
        del doc["versions"]["1.0.0"]
    return doc


def test_case_a_every_version_seen_is_flagged_gives_unknown(demo):
    world = demo
    world.record = _testpkg_with_102()
    state = {"target": "1.0.1", "rules": ["new_dependency"], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
             "flagged": ["1.0.0", "1.0.1"]}
    p = _state(TESTPKG_W.slug, state)
    r = release.dispatch(TESTPKG_W)
    assert r["verdict"] == "UNKNOWN" and r["rule"].startswith(NO_CLEAN)
    assert len(world.alerts) == 1 and json.loads(p.read_text()) == state
    assert not any("/tags" in c for c in world.calls) and _recheck(r)["result"] == "PASS"


def test_case_b_the_clean_version_unpublished_gives_unknown_and_version_removed(demo):
    world = demo
    world.record = _testpkg_with_102(drop_100=True)
    state = {"target": "1.0.1", "rules": ["new_dependency"], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
             "flagged": ["1.0.1"]}
    _state(TESTPKG_W.slug, state)
    r = release.dispatch(TESTPKG_W)
    removed = "1.0.0 was in the registry at the last check and is gone now"
    assert r["verdict"] == "UNKNOWN" and NO_CLEAN in r["rule"] and "version removed: 1.0.0" in r["rule"]
    assert removed in r["package"]["evidence"] and r["package"]["rules_fired"] == ["version_removed"]
    assert len(world.alerts) == 1
    sent = world.alerts[0]
    assert NO_CLEAN in sent["rule"] and removed in sent["package"]["evidence"]
    assert not any("/tags" in c for c in world.calls) and _recheck(r)["result"] == "PASS"


# ---------- Q-13d-11: the re-check compares the verdict and the good pin target ----------

def test_recheck_mismatch_when_one_flagged_byte_moves_the_verdict(demo, monkeypatch):
    world = demo
    world.script = axios_script()
    release.dispatch(AXIOS)
    doc = _axios()
    del doc["versions"]["1.14.1"]
    doc["dist-tags"]["latest"] = "1.14.0"
    world.record = doc
    _at(monkeypatch, "10:40")
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and _recheck(r)["result"] == "PASS"
    raw = json.dumps(r)
    edited = raw.replace('"flagged": ["1.14.1"]', '"flagged": ["1.14.0"]')
    assert len(edited) == len(raw) and edited != raw   # one byte: ALERT would now be REVIEW
    assert _recheck(json.loads(edited))["result"] == "MISMATCH"


def test_recheck_mismatch_when_one_target_byte_moves_the_good_pin_target(demo):
    world = demo
    doc = json.loads(TESTPKG.read_text())
    doc["versions"]["1.0.1"]["scripts"] = {}            # 1.0.1 adds only ms (not flagged)
    _copy(doc, "1.0.1", "1.0.2")
    _copy(doc, "1.0.1", "1.0.3", evil="1.0.0")
    doc["dist-tags"]["latest"] = "1.0.3"
    world.record = doc
    world.tags = ["v1.0.0", "v1.0.1", "v1.0.2", "v1.0.3"]
    _state(TESTPKG_W.slug, {"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
                            "flagged": []})
    world.script = [text("1.0.3 adds evil.", 1)]
    r = release.dispatch(TESTPKG_W)
    assert r["package"]["bad"] == "1.0.3" and r["package"]["good"] == "1.0.2"
    assert _recheck(r)["result"] == "PASS"
    raw = json.dumps(r)
    edited = raw.replace('"last_seen": {"target": "1.0.1"', '"last_seen": {"target": "1.0.0"')
    assert len(edited) == len(raw) and edited != raw   # base 1.0.0: good would be 1.0.0
    out = _recheck(json.loads(edited))
    assert out["result"] == "MISMATCH" and "good" in out["reason"]


# ---------- Q-13d-12: the release page reads the same base as the tag rule ----------

def test_release_page_reads_the_repository_of_the_check_base():
    doc = rules.load(REPLAY.read_bytes())
    doc["versions"]["1.14.0"]["repository"] = "github:attacker1/axios"   # new since the last check
    last = {"target": "1.13.6", "versions": ["1.13.5", "1.13.6"], "judged": ["1.13.5", "1.13.6"], "flagged": []}
    assert rules.base(doc, last) == "1.13.6"
    assert urls.release_page_urls(doc, last)[0] == "https://github.com/axios/axios/releases"
    no_clean = {"target": "1.14.1", "versions": ["1.14.1"], "judged": ["1.14.1"], "flagged": ["1.14.1"]}
    doc["versions"]["1.15.0"] = dict(doc["versions"]["1.14.1"], version="1.15.0")
    assert rules.no_clean_base(doc, no_clean)
    assert urls.release_page_urls(doc, no_clean) == ["https://www.npmjs.com/package/axios"]


# ---------- Q-13d-16: the "fix not prepared" exception is only for a recomputed ALERT ----------

def _fix_not_prepared(world):
    """A true receipt: the rules give ALERT, the pin step fails (the demo repo has no
    pagelog-test-package), so the receipt is UNKNOWN "...; fix not prepared: ..."."""
    doc = json.loads(TESTPKG.read_text())
    world.record = doc
    world.tags = ["v1.0.0"]
    world.script = [text("1.0.1 adds ms.", 1)]
    r = release.dispatch(TESTPKG_W)
    assert r["verdict"] == "UNKNOWN" and "; fix not prepared: " in r["rule"]
    assert _recheck(r)["result"] == "PASS"
    return r


@pytest.mark.parametrize("verdict", ["NO CHANGE", "IGNORED", "REVIEW"])
def test_fix_not_prepared_never_passes_where_the_rules_give_another_verdict(demo, monkeypatch, verdict):
    from pagelog.core import interfaces
    r = _fix_not_prepared(demo)
    monkeypatch.setattr(interfaces, "release_outcome",
                        lambda *a: {"verdict": verdict, "bad": r["package"]["bad"],
                                    "good": r["package"]["good"]})
    out = _recheck(r)
    assert out["result"] == "MISMATCH" and verdict in out["reason"]


def test_unknown_without_the_fix_step_as_reason_is_a_mismatch(demo):
    r = _fix_not_prepared(demo)
    edited = json.loads(json.dumps(r))
    edited["rule"] = edited["rule"].replace("; fix not prepared: ", "; card not sent: (fix not prepared) ")
    assert "fix not prepared" in edited["rule"] and "; fix not prepared: " not in edited["rule"]
    assert _recheck(edited)["result"] == "MISMATCH"


def test_an_alert_with_a_card_edited_to_fix_not_prepared_is_a_mismatch(demo):
    """Q-13d-17: a fix card went out, so the fix was prepared; the exception does not apply."""
    world = demo
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and r["package"]["card_id"] and _recheck(r)["result"] == "PASS"
    edited = json.loads(json.dumps(r))
    edited["verdict"] = "UNKNOWN"
    edited["rule"] += "; fix not prepared: x"
    assert _recheck(edited)["result"] == "MISMATCH"
