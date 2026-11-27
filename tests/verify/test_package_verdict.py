"""Ticket 09b (TC69, Q-09b-4): a package receipt with `package.last_seen` re-checks the verdict,
the flags and the good pin target (PASS or MISMATCH). A receipt without `last_seen` (a 13a
receipt, or one edited) does not record the seen version it was judged against: the copy hash
and `rules_fired` are still checked, the verdict and good pin are not, and the result is
RECORD ONLY, never PASS."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "release"))
from release_world import DEMO, TESTPKG, World, axios_script, text  # noqa: E402

from pagelog import release  # noqa: E402
from pagelog.core import config, store  # noqa: E402
from pagelog.core.interfaces import WatchConfig  # noqa: E402
from pagelog.verify import recheck  # noqa: E402

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
TESTPKG_W = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    config.set_value("demo_repo", DEMO)
    return w


def _recheck(r):
    return recheck(store.read_cache(r["watch"], r["copy_filename"]), None, r)


def _true_alert(world):
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and _recheck(r)["result"] == "PASS"
    return r


def _without_last_seen(r):
    e = json.loads(json.dumps(r))
    del e["package"]["last_seen"]
    return e


def _no_last_seen_cases(world):
    """True receipts made by dispatch, then last_seen deleted (13a wrote none)."""
    out = [_true_alert(world)]
    for r in out[:]:
        assert r["package"]["rules_fired"]
    doc = json.loads(TESTPKG.read_text())
    world.record = doc
    world.tags = ["v1.0.0"]
    world.script = [text("1.0.1 adds ms.", 1)]
    out.append(release.dispatch(TESTPKG_W))                 # UNKNOWN fix not prepared
    return [_without_last_seen(r) for r in out]


def test_true_receipts_without_last_seen_are_record_only(world):
    for e in _no_last_seen_cases(world):
        out = _recheck(e)
        assert out["result"] == "RECORD ONLY", out
        assert "verdict and good pin not checked" in out["reason"]


@pytest.mark.parametrize("verdict", ["NO CHANGE", "IGNORED"])
def test_edited_verdicts_without_last_seen_are_record_only_never_pass(world, verdict):
    e = _without_last_seen(_true_alert(world))
    e["verdict"] = verdict
    assert _recheck(e)["result"] == "RECORD ONLY"


def test_edited_good_without_last_seen_is_record_only(world):
    e = _without_last_seen(_true_alert(world))
    e["package"]["good"] = "9.9.9"
    assert _recheck(e)["result"] == "RECORD ONLY"


def test_rules_fired_changed_without_last_seen_is_a_mismatch(world):
    e = _without_last_seen(_true_alert(world))
    e["package"]["rules_fired"] = ["version_removed"]
    assert _recheck(e)["result"] == "MISMATCH"


def test_a_true_13d_receipt_passes(world):
    world.record = json.loads(TESTPKG.read_text())
    world.tags = ["v1.0.0"]
    world.script = [text("1.0.1 adds ms.", 1)]
    r = release.dispatch(TESTPKG_W)
    assert "last_seen" in r["package"] and _recheck(r)["result"] == "PASS"


def test_a_true_alert_receipt_with_last_seen_passes_and_an_edited_verdict_is_a_mismatch(world):
    r = _true_alert(world)
    assert "last_seen" in r["package"]
    e = json.loads(json.dumps(r))
    e["verdict"] = "IGNORED"
    assert _recheck(e)["result"] == "MISMATCH"
