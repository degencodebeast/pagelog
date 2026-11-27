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
    r["package"]["last_seen"] = dict(OLD_STATE)
    out = _recheck(r, copy)
    assert out["result"] == "RULES CHANGED" and "no `judged`" in out["reason"]
    assert out["today_result"] == "ALERT"


def test_an_old_state_receipt_that_still_replays_stays_pass(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["package"]["last_seen"] = dict(OLD_STATE)
    assert _recheck(r, copy)["result"] == "PASS"


def test_a_mismatch_with_a_judged_state_stays_mismatch(written):
    r, copy = written
    r = _copy.deepcopy(r)
    r["verdict"], r["rule"] = "NO CHANGE", "axios 1.14.1 was checked before"
    r["package"]["last_seen"] = {**OLD_STATE, "judged": ["1.14.0", "1.14.1"]}
    assert _recheck(r, copy)["result"] == "MISMATCH"
