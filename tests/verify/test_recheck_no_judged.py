"""Q-13f-20: a package receipt whose last_seen was written before `judged` re-checks as
RULES CHANGED (not MISMATCH) when it no longer replays; one that still replays stays PASS."""
import copy as _copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "release"))
from release_world import World, axios_script   # noqa: E402
from pagelog import release                      # noqa: E402
from pagelog.core import store                   # noqa: E402
from pagelog.core.interfaces import WatchConfig  # noqa: E402
from pagelog.verify import recheck               # noqa: E402

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
OLD_STATE = {"target": "1.14.1", "rules": ["new_dependency", "no_matching_tag",
                                           "trusted_publisher_dropped"],
             "versions": ["1.13.5", "1.13.6", "1.14.0", "1.14.1"], "flagged": ["1.14.1"]}


@pytest.fixture
def written(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    return r, store.read_cache(r["watch"], r["copy_filename"])


def _recheck(r, copy):
    return recheck(copy, None, r)


def test_an_axios_no_change_receipt_written_with_an_old_state_is_rules_changed(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["verdict"], r["rule"] = "NO CHANGE", "axios 1.14.1 was checked before"
    r["package"]["last_seen"], r["package"]["good"] = dict(OLD_STATE), None
    out = _recheck(r, copy)
    assert out["result"] == "RULES CHANGED" and "no `judged`" in out["reason"]
    assert out["today_result"] == "ALERT"


def test_an_old_state_receipt_that_still_replays_stays_pass(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["package"]["last_seen"] = dict(OLD_STATE)
    assert _recheck(r, copy)["result"] == "PASS"


def _r1(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["verdict"], r["rule"] = "NO CHANGE", "axios 1.14.1 was checked before"
    r["package"]["last_seen"], r["package"]["good"] = dict(OLD_STATE), None
    return r, copy


def test_the_untampered_old_receipt_is_rules_changed(written):
    r, copy = _r1(written)
    assert _recheck(r, copy)["result"] == "RULES CHANGED"


@pytest.mark.parametrize("edit", [
    lambda r: r.update(verdict="ALERT"),
    lambda r: r["package"].update(rules_fired=["new_dependency"]),
    lambda r: r["package"].update(good="1.13.6"),
], ids=["verdict", "rules_fired", "good"])
def test_a_tampered_old_receipt_is_mismatch(written, edit):
    r, copy = _r1(written)
    edit(r)
    assert _recheck(r, copy)["result"] == "MISMATCH"


def _new_receipt(monkeypatch, tmp_path):
    """A second check, written with `judged`: the target is the only judged version."""
    import json
    world = World(monkeypatch, tmp_path)
    world.script = axios_script()
    from pagelog.release import flow
    p = flow._seen_path("axios")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"target": "1.14.1", "rules": [], "flagged": ["1.14.1"],
                             "versions": ["1.13.5", "1.13.6", "1.14.0", "1.14.1"], "judged": ["1.14.1"]}))
    doc = _copy.deepcopy(world.record)
    doc["versions"]["1.14.2"] = {**doc["versions"]["1.14.1"], "version": "1.14.2"}
    doc["dist-tags"]["latest"] = "1.14.2"
    world.record = doc
    r = release.dispatch(AXIOS)
    return r, store.read_cache(r["watch"], r["copy_filename"])


@pytest.mark.parametrize("tamper", [False, True], ids=["judged removed alone", "and verdict edited"])
def test_a_new_receipt_with_judged_removed_is_mismatch(monkeypatch, tmp_path, tamper):
    r, copy = _new_receipt(monkeypatch, tmp_path)
    assert r["verdict"] == "UNKNOWN" and "judged" in r["package"]["last_seen"]
    assert _recheck(r, copy)["result"] == "PASS"
    r = _copy.deepcopy(r)
    del r["package"]["last_seen"]["judged"]
    if tamper:
        r["verdict"] = "REVIEW"
    assert _recheck(r, copy)["result"] == "MISMATCH"


def test_a_mismatch_with_a_judged_state_stays_mismatch(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["verdict"], r["rule"] = "NO CHANGE", "axios 1.14.1 was checked before"
    r["package"]["last_seen"] = {**OLD_STATE, "judged": ["1.14.0", "1.14.1"]}
    assert _recheck(r, copy)["result"] == "MISMATCH"
