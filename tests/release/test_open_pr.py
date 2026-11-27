"""release.open_pr: the pin PR, its own `approve` receipt, and no retry on a 403."""
import json

import pytest

from release_world import REPLAY, axios_script
from pagelog import release
from pagelog.core import cards, store
from pagelog.core.interfaces import WatchConfig

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")


def card_for(world):
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    return r, r["package"]["card_id"]


def test_approved_card_opens_the_pin_pr(world, monkeypatch):
    r, cid = card_for(world)
    cards.decide(cid, "approved")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:45:00Z")
    a = release.open_pr(cid)
    assert a["kind"] == "approve" and a["verdict"] is None and "PR opened" in a["rule"]
    assert cards.get(cid).state == "done" and world.confirmed == ["https://github.com/example/pull/2"]
    pull = world.pulls[0]
    assert pull["head"].startswith("pagelog-") and pull["base"] == "main"
    assert pull["title"] == "Pin axios to 1.14.0 (suspect release 1.14.1)"
    assert pull["body"].startswith("Replay of a saved record")
    assert pull["body"].endswith("Approved: 2026-11-28T09:45:00+00:00")
    posts = [c.split("/repos/example-owner/demo-app", 1)[1] for c in world.calls
             if c.startswith("POST") and "/gateway/github/" in c]
    assert posts == ["/git/blobs", "/git/blobs", "/git/trees", "/git/commits", "/git/refs", "/pulls"]
    assert not any("merge" in c for c in world.calls)
    assert json.loads(store.read_cache("axios", f"{r['stamp']}.json")) is not None


def test_a_403_writes_its_own_approve_receipt_and_never_retries(world, monkeypatch):
    r, cid = card_for(world)
    cards.decide(cid, "approved")
    before = store.read_cache("axios", f"{r['stamp']}.json")
    world.refuse[r"/pulls$"] = "endpoint is not in allowed list"
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:46:00Z")
    a = release.open_pr(cid)
    assert a["kind"] == "approve" and a["verdict"] == "UNKNOWN"
    assert a["refusals"][0]["layer"] == "our_allow_list" and "PR not opened" in a["rule"]
    assert sum(1 for c in world.calls if c.endswith("/pulls")) == 1
    assert world.alerts[-1]["id"] == a["id"] and cards.get(cid).state == "approved"
    assert store.read_cache("axios", f"{r['stamp']}.json") == before   # check receipt untouched
    assert json.loads(store.read_cache("axios", f"{a['stamp']}.json"))["kind"] == "approve"


@pytest.mark.parametrize("state", ["pending", "declined", "done"])
def test_a_card_that_is_not_approved_opens_nothing(world, monkeypatch, state):
    _, cid = card_for(world)
    if state != "pending":
        cards.decide(cid, state)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:45:00Z")
    n = len(world.calls)
    a = release.open_pr(cid)
    assert a["kind"] == "approve" and a["rule"].startswith(f"PR not tried: card is {state}")
    assert world.calls[n:] == [] and world.pulls == []


def test_no_second_try_after_a_403(world, monkeypatch):
    _, cid = card_for(world)
    cards.decide(cid, "approved")
    world.refuse[r"/pulls$"] = "endpoint is not in allowed list"
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:45:00Z")
    release.open_pr(cid)
    world.refuse.clear()
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:46:00Z")
    n, receipts = len(world.calls), len(list(store.cache_dir("axios").glob("*.json")))
    with pytest.raises(ValueError, match="no second try"):
        release.open_pr(cid)
    assert world.calls[n:] == [] and world.pulls == []
    assert len(list(store.cache_dir("axios").glob("*.json"))) == receipts


def test_no_second_pr_after_success(world, monkeypatch):
    _, cid = card_for(world)
    cards.decide(cid, "approved")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:45:00Z")
    release.open_pr(cid)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:46:00Z")
    with pytest.raises(ValueError, match="no second try"):
        release.open_pr(cid)
    assert len(world.pulls) == 1


def test_an_expired_card_is_checked_before_any_github_call(world, monkeypatch):
    _, cid = card_for(world)
    cards.decide(cid, "approved")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-29T10:00:00Z")   # 24 h 20 min after the card
    n = len(world.calls)
    a = release.open_pr(cid)
    assert a["rule"].startswith("PR not tried: card is older than 24 hours")
    assert world.calls[n:] == [] and world.pulls == []


def test_branch_must_start_with_pagelog(world):
    from pagelog.release import pr
    with pytest.raises(ValueError):
        pr._open({"repo": "a/b", "branch": "main", "files": {}}, [])


def test_replay_report_prints_rules_tools_cost_and_pin_diff(capsys):
    import run_replay
    assert run_replay.main() == 0
    out = capsys.readouterr().out
    assert out.startswith("Replay of a saved record")
    for line in ("no_matching_tag: FIRED", "new_dependency: FIRED", "new_install_script: not fired",
                 "trusted_publisher_dropped: FIRED", "cross-check: match", "total: USD",
                 '+    "axios": "1.14.0"'):
        assert line in out
