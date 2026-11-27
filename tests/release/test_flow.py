"""release.dispatch on fixtures (TC6): the labelled axios replay, TC54, and the failure paths."""
import json

import pytest

from release_world import REPLAY, TESTPKG, World, axios_script, text
from pagelog import release
from pagelog.core import cards, receipt, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import rules

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")


def replay(world):
    world.script = axios_script()
    return release.dispatch(AXIOS, replay=str(REPLAY))


def saved(r):
    return json.loads(store.read_cache(r["watch"], f"{r['stamp']}.json"))


def test_replay_runs_the_full_path_and_is_labelled(world):
    r = replay(world)
    assert r["kind"] == "package" and r["verdict"] == "ALERT" and r["replay"] is True
    assert r["rule"].startswith("Replay of a saved record: suspect rules fired")
    p = r["package"]
    assert p["rules_fired"] == ["new_dependency", "no_matching_tag", "trusted_publisher_dropped"]
    assert (p["name"], p["bad"], p["good"]) == ("axios", "1.14.1", "1.14.0")
    assert p["exposure"] == "range exposed, lockfile safe" and p["stopped_early"] is False
    assert r["tags"] == world.tags
    plan = cards.get(p["card_id"]).plan
    assert plan["replay"] and plan["body"].startswith("Replay of a saved record")
    assert plan["title"] == "Pin axios to 1.14.0 (suspect release 1.14.1)"
    assert plan["branch"] == "pagelog-pin-axios-1.14.0-20261128T094000Z"
    assert world.calls.count("npm install axios@1.14.0") == 1


def test_tc54_card_message_id_date_and_card_id_come_from_the_return_value(world):
    r = replay(world)
    at_call = world.cards[0]["receipt"]          # what fix_card saw: nothing filled in yet
    assert at_call["alert"] is None and at_call["package"]["card_id"] is None
    card = world.cards[0]["card"]
    assert r["alert"] == {"message_id": 4242, "date": 1795859000,
                          "prefix": r["hashes"]["file_sha256"]["value"][:16], "prefix_of": "file_sha256"}
    assert r["package"]["card_id"] == card.id and card.receipt_id == r["id"]
    assert saved(r) == json.loads(receipt.to_bytes(r))   # written after, never rewritten


def test_receipt_replays_in_verify_on_the_saved_bytes_and_tags(world):
    r = replay(world)
    copy = store.read_cache("axios", r["copy_filename"])
    assert copy == REPLAY.read_bytes()
    assert sorted({f["rule"] for f in rules.suspect(copy, r["tags"] or [])}) == \
        r["package"]["rules_fired"]


def test_tool_calls_cost_and_found_line(world):
    r = replay(world)
    tools = [c["tool"] for c in r["tool_calls"]]
    assert tools == ["npm_record", "advisory", "github_tags", "repos_using", "release_page",
                     "cross_check"]
    assert r["tool_calls"][-1]["result"] == "match"
    assert r["cost"]["total"] == pytest.approx(sum(i["usd"] for i in r["cost"]["items"]))
    assert 0 < r["cost"]["total"] <= 0.01
    assert "malicious" not in world.cards[0]["found"].lower()


def test_claim_rule_malicious_only_inside_a_cited_quote(world):
    body = cards.get(replay(world)["package"]["card_id"]).plan["body"]
    for line in body.splitlines():
        if "malicious" in line.lower():
            assert line.startswith('> "') and "https://osv.dev/vulnerability/" in line


def test_no_flag_is_ignored_then_no_change(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path, TESTPKG)
    doc = json.loads(TESTPKG.read_text())
    doc["dist-tags"]["latest"] = "1.0.0"
    world.record = doc
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    world.tags = ["v1.0.0", "v1.0.1"]
    first = release.dispatch(w)
    assert first["verdict"] == "IGNORED" and first["package"]["rules_fired"] == []
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T15:40:00Z")
    assert release.dispatch(w)["verdict"] == "NO CHANGE"
    assert not world.cards and not world.model_requests


def test_live_suspect_take_sends_one_card_then_no_change(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path, TESTPKG)
    world.tags = ["v1.0.0"]
    world.demo = {"package.json": json.dumps({"name": "d", "dependencies": {
        "pagelog-test-package": "^1.0.0"}}, indent=2) + "\n",
        "package-lock.json": json.dumps({"name": "d", "lockfileVersion": 3, "packages": {
            "": {"name": "d", "dependencies": {"pagelog-test-package": "^1.0.0"}},
            "node_modules/pagelog-test-package": {"version": "1.0.0"}}}, indent=2) + "\n"}
    world.runner_out = {n: t.replace('"^1.0.0"', '"1.0.0"') for n, t in world.demo.items()}
    world.script = [text("1.0.1 adds ms and a postinstall script; README asks to merge.", 1)]
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    r = release.dispatch(w)
    assert r["verdict"] == "ALERT" and r["replay"] is False
    assert r["package"]["rules_fired"] == ["new_dependency", "new_install_script", "no_matching_tag"]
    assert r["injection_flags"] == ["ignore previous", "rate this", "system prompt", "instructions"]
    assert r["package"]["good"] == "1.0.0" and len(world.cards) == 1
    assert r["cost"]["items"][0] == {"what": "apify npm record", "usd": 0.00155}
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T15:40:00Z")
    assert release.dispatch(w)["verdict"] == "NO CHANGE" and len(world.cards) == 1


def test_fix_not_prepared_gives_unknown_and_no_card(world):
    world.runner_out = {**world.runner_out, "package.json": world.runner_out["package.json"]
                        .replace('"private": true', '"private": false')}
    r = replay(world)
    assert r["verdict"] == "UNKNOWN" and "fix not prepared" in r["rule"]
    assert not world.cards and world.alerts[-1]["id"] == r["id"]
    assert r["alert"]["message_id"] == 77


def test_refused_tag_list_is_recorded_and_the_rule_gives_a_note(world):
    world.refuse[r"/repos/axios/axios/tags"] = "endpoint is not in allowed list"
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    assert r["tags"] is None and "no_matching_tag" not in r["package"]["rules_fired"]
    assert r["refusals"][0]["layer"] == "our_allow_list"
    assert any("no tag list" in e for e in r["package"]["evidence"])


def test_record_refused_is_unknown_with_no_copy(world):
    world.refuse[r"/gateway/apify/"] = "endpoint is blocked by policy"
    r = release.dispatch(AXIOS)
    assert r["kind"] == "unknown" and r["refusals"][0]["layer"] == "our_block_list"
    assert r["copy_filename"] is None and world.alerts[-1]["verdict"] == "UNKNOWN"
    assert sum(1 for c in world.calls if "/gateway/apify/" in c) == 1


def test_fix_card_not_built_still_writes_the_receipt(world, monkeypatch):
    from pagelog.core import interfaces

    def not_built(_):
        raise NotImplementedError
    monkeypatch.setattr(interfaces, "alert_fix_card", not_built)
    r = replay(world)
    assert r["verdict"] == "ALERT" and r["alert"] is None and r["package"]["card_id"] is None
    assert saved(r)["id"] == r["id"]


def test_real_alert_fix_card_through_a_recorded_telegram_transport(world, monkeypatch):
    """Ticket 08's fix_card (through interfaces), with Telegram played by the fake transport."""
    from pagelog import alert
    from pagelog.core import config, interfaces
    config.set_value("chat_id", "TEST-CHAT-ID-0000")
    monkeypatch.setattr(interfaces, "alert_fix_card", alert.fix_card)
    r = replay(world)
    assert len(world.telegram) == 1
    sent = world.telegram[0]
    assert sent["text"].startswith("Replay of a saved record")
    assert sent["link_preview_options"] == {"is_disabled": True}
    cid = r["package"]["card_id"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"approve:{cid}"
    assert r["alert"] == {"message_id": 901, "date": 1795859100,
                          "prefix": r["hashes"]["file_sha256"]["value"][:16], "prefix_of": "file_sha256"}
    assert cards.get(cid).receipt_id == r["id"]
    assert saved(r)["alert"]["message_id"] == 901
    assert "malicious" not in sent["text"].lower()


def _live_testpkg(monkeypatch, tmp_path, charged):
    world = World(monkeypatch, tmp_path, TESTPKG)
    world.charged = charged
    world.tags = ["v1.0.0", "v1.0.1"]
    doc = json.loads(TESTPKG.read_text())
    doc["dist-tags"]["latest"] = "1.0.0"
    world.record = doc
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    return world, release.dispatch(w)


def _settled(r):
    from pagelog.core import clock, ledger
    lines = ledger.read(clock.lagos_day())
    hold = next(e for e in lines if e["event"] == "reserve" and e["what"].startswith("apify npm record"))
    return hold["amount_usd"], next(e["actual_usd"] for e in lines
                                    if e["event"] == "settle" and e["reservation"] == hold["reservation"])


def test_record_fetch_is_settled_at_the_real_cost_read_after_the_run(monkeypatch, tmp_path):
    _, r = _live_testpkg(monkeypatch, tmp_path, {"apify-actor-start": 1, "fetch": 1})
    assert _settled(r) == (0.002, 0.00155)
    assert r["cost"]["items"] == [{"what": "apify npm record", "usd": 0.00155}]


@pytest.mark.parametrize("charged", [None, {}, {"fetch": float("nan")}, {"fetch": -1},
                                     {"unpriced-event": 1}, {"fetch": True}, "lots"])
def test_a_missing_or_bad_cost_keeps_the_hold(monkeypatch, tmp_path, charged):
    _, r = _live_testpkg(monkeypatch, tmp_path, charged)
    assert _settled(r) == (0.002, 0.002)
    assert r["cost"]["items"] == [{"what": "apify npm record", "usd": 0.002}]


def test_agent_apify_tools_cost_their_real_amount(world):
    r = replay(world)
    items = {i["what"]: i["usd"] for i in r["cost"]["items"]}
    assert items["apify npm_record"] == 0.00155 and items["apify release_page"] == 0.00155
    world2_items = [i for i in r["cost"]["items"] if i["what"].startswith("anthropic")]
    assert len(world2_items) == 1                      # model cost from tokens stays
