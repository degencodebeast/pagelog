"""The release flow prices an Apify run at its real cost; the hold (USD 0.002) only when the cost
is missing or bad. One investigation hold is settled once."""
import json

import httpx
import pytest

from release_world import REPLAY, TESTPKG, World, axios_script, text
from pagelog import release
from pagelog.core import clock, ledger
from pagelog.core.interfaces import WatchConfig

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
TEST_WATCH = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
HOLD = 0.002


def charge(world, counts, status=None):
    """Make the fake Apify reply carry these charged-event counts (None: no field at all)."""
    original = world.apify

    def apify(req: httpx.Request) -> httpx.Response:
        resp = original(req)
        if req.method != "POST":
            return resp
        body = json.loads(resp.content)
        if counts is not None:
            body["data"]["chargedEventCounts"] = counts
        if status:
            body["data"]["status"] = status
        return httpx.Response(200, json=body)
    world.apify = apify


def live_testpkg(monkeypatch, tmp_path, counts):
    world = World(monkeypatch, tmp_path, TESTPKG)
    charge(world, counts)
    doc = json.loads(TESTPKG.read_text())
    doc["dist-tags"]["latest"] = "1.0.0"
    world.record, world.tags = doc, ["v1.0.0", "v1.0.1"]
    return world, release.dispatch(TEST_WATCH)


def holds_and_settles():
    lines = ledger.read(clock.lagos_day())
    reserves = {e["reservation"]: e for e in lines if e["event"] == "reserve"}
    return [(reserves[e["reservation"]]["what"], reserves[e["reservation"]]["amount_usd"],
             e["actual_usd"]) for e in lines if e["event"] == "settle"]


def test_release_cost_record_fetch_settles_at_its_real_cost(monkeypatch, tmp_path):
    _, r = live_testpkg(monkeypatch, tmp_path, {"apify-actor-start": 1, "fetch": 1})
    assert holds_and_settles() == [("apify npm record pagelog-test-package", HOLD, 0.00155)]
    assert r["cost"]["items"] == [{"what": "apify npm record", "usd": 0.00155}]
    assert r["cost"]["total"] == 0.00155


def test_release_cost_the_cap_is_the_boundary(monkeypatch, tmp_path):
    _, r = live_testpkg(monkeypatch, tmp_path, {"fetch": 33})       # 0.0495 <= 0.05: kept
    assert r["cost"]["items"][0]["usd"] == 0.0495
    _, r = live_testpkg(monkeypatch, tmp_path / "b", {"fetch": 34})   # 0.051 > 0.05: the hold
    assert r["cost"]["items"][0]["usd"] == HOLD


@pytest.mark.parametrize("counts", [None, {}, {"fetch": float("nan")}, {"fetch": None}, {"fetch": -1},
                                    {"unpriced-event": 1}, {"fetch": True}, {"fetch": 1.5},
                                    "lots", ["fetch"]])
def test_release_cost_a_missing_or_bad_cost_settles_at_the_hold(monkeypatch, tmp_path, counts):
    _, r = live_testpkg(monkeypatch, tmp_path, counts)
    assert holds_and_settles()[0][1:] == (HOLD, HOLD)
    assert r["cost"]["items"] == [{"what": "apify npm record", "usd": HOLD}]


def test_release_cost_a_run_that_is_not_final_settles_at_the_hold(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path, TESTPKG)
    charge(world, {"fetch": 1}, status="RUNNING")
    r = release.dispatch(TEST_WATCH)
    assert r["kind"] == "unknown"
    assert holds_and_settles()[0][1:] == (HOLD, HOLD)


def investigate(monkeypatch, tmp_path, counts):
    world = World(monkeypatch, tmp_path)
    charge(world, counts)
    world.script = axios_script()
    return world, release.dispatch(AXIOS, replay=str(REPLAY))


def test_release_cost_agent_tools_add_their_real_cost(monkeypatch, tmp_path):
    _, r = investigate(monkeypatch, tmp_path, {"apify-actor-start": 1, "fetch": 1})
    items = {i["what"]: i["usd"] for i in r["cost"]["items"]}
    assert items["apify npm_record"] == 0.00155 and items["apify release_page"] == 0.00155


def test_release_cost_agent_tool_with_no_cost_adds_the_hold(monkeypatch, tmp_path):
    _, r = investigate(monkeypatch, tmp_path, None)
    items = {i["what"]: i["usd"] for i in r["cost"]["items"]}
    assert items["apify npm_record"] == HOLD and items["apify release_page"] == HOLD


def test_release_cost_one_investigation_hold_is_settled_once_and_equals_the_receipt(monkeypatch, tmp_path):
    _, r = investigate(monkeypatch, tmp_path, {"apify-actor-start": 1, "fetch": 1})
    agent = [s for s in holds_and_settles() if s[0].startswith("agent ")]
    assert len(agent) == 1 and len(holds_and_settles()) == 1       # replay: no record fetch
    _, hold, actual = agent[0]
    assert hold == 0.01 and actual <= 0.01
    assert actual == r["cost"]["total"]
    assert sum(i["usd"] for i in r["cost"]["items"]) == pytest.approx(actual, abs=1e-8)
