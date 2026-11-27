"""Ticket 09b (TC69): a package receipt re-check compares the verdict, the flags and the good
pin target on every package receipt. A receipt cannot choose its re-check scope by deleting
`package.last_seen`."""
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


def test_deleting_last_seen_and_editing_the_verdict_is_a_mismatch(world):
    e = _without_last_seen(_true_alert(world))
    e["verdict"] = "IGNORED"
    out = _recheck(e)
    assert out["result"] == "MISMATCH" and "verdict" in out["reason"]


def test_deleting_last_seen_and_editing_good_is_a_mismatch(world):
    r = _true_alert(world)
    e = _without_last_seen(r)
    e["package"]["good"] = "9.9.9"
    out = _recheck(e)
    assert out["result"] == "MISMATCH" and "good" in out["reason"]


def test_a_true_receipt_without_last_seen_still_passes(world):
    """A 13a-style receipt: no last_seen, a first check, so the rules agree with it."""
    assert _recheck(_without_last_seen(_true_alert(world)))["result"] == "PASS"


def test_a_true_13d_receipt_passes(world):
    world.record = json.loads(TESTPKG.read_text())
    world.tags = ["v1.0.0"]
    world.script = [text("1.0.1 adds ms.", 1)]
    r = release.dispatch(TESTPKG_W)
    assert "last_seen" in r["package"] and _recheck(r)["result"] == "PASS"
