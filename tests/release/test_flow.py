"""release.dispatch on fixtures (TC6): the labelled axios replay, TC54, and the failure paths."""
import json

import pytest

from release_world import REPLAY, TESTPKG, World, axios_script, synthetic_lock, text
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
    assert p["exposure"] == "range allows 1.14.1; lockfile pins 1.14.0" and p["stopped_early"] is False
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
            "node_modules/pagelog-test-package": synthetic_lock("1.0.0")}}, indent=2) + "\n"}
    world.runner_out = {n: t.replace('"^1.0.0"', '"1.0.0"') for n, t in world.demo.items()}
    world.script = [text("1.0.1 adds ms and a postinstall script; README asks to merge.", 1)]
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    r = release.dispatch(w)
    assert r["verdict"] == "ALERT" and r["replay"] is False
    assert r["package"]["rules_fired"] == ["new_dependency", "new_install_script", "no_matching_tag"]
    assert r["injection_flags"] == ["ignore previous", "rate this", "system prompt", "instructions"]
    assert r["package"]["good"] == "1.0.0" and len(world.cards) == 1
    assert r["cost"]["items"][0] == {"what": "apify npm record", "usd": 0.002}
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
    assert r["verdict"] == "ALERT" and r["package"]["card_id"] is None
    assert r["alert"]["message_id"] == 77 and len(world.alerts) == 1   # the plain fallback alert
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
    assert sent["text"].startswith("REPLAY of a saved record, not a live check.")
    assert sent["link_preview_options"] == {"is_disabled": True}
    cid = r["package"]["card_id"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"approve:{cid}"
    assert r["alert"] == {"message_id": 901, "date": 1795859100,
                          "prefix": r["hashes"]["file_sha256"]["value"][:16], "prefix_of": "file_sha256"}
    assert cards.get(cid).receipt_id == r["id"]
    assert saved(r)["alert"]["message_id"] == 901
    assert "malicious" not in sent["text"].lower()


def _rec(**kw):
    d = json.loads(REPLAY.read_text())
    d.update(kw)
    return d


def _latest(d):
    return d["versions"]["1.14.1"]


ODD = {
    "version-is-string": lambda d: d["versions"].__setitem__("1.14.1", "oops"),
    "deps-is-list": lambda d: _latest(d).__setitem__("dependencies", ["x"]),
    "deps-value-is-list": lambda d: _latest(d).__setitem__("dependencies", {"x": ["1"]}),
    "scripts-is-string": lambda d: _latest(d).__setitem__("scripts", "postinstall"),
    "dist-tags-is-string": lambda d: d.__setitem__("dist-tags", "1.14.1"),
    "dist-tags-is-list": lambda d: d.__setitem__("dist-tags", ["1.14.1"]),
    "latest-is-list": lambda d: d.__setitem__("dist-tags", {"latest": ["1.14.1"]}),
    "time-is-list": lambda d: d.__setitem__("time", ["x"]),
    "npm-user-is-string": lambda d: _latest(d).__setitem__("_npmUser", "me"),
    "versions-is-list": lambda d: d.__setitem__("versions", ["1.0.0"]),
}


@pytest.mark.parametrize("name", sorted(ODD))
def test_an_odd_record_shape_gives_unknown_and_an_alert(world, tmp_path, name):
    d = _rec()
    ODD[name](d)
    p = tmp_path / "odd.json"
    p.write_text(json.dumps(d))
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(p))
    assert r["kind"] == "unknown" and r["verdict"] == "UNKNOWN"
    assert r["rule"].startswith("record not usable") and world.alerts[-1]["id"] == r["id"]
    assert not world.cards


@pytest.mark.parametrize("body", [b"[" * 100000, b'{"versions": {}, "x": ' + b"[" * 200000 + b"]" * 200000 + b"}"])
def test_deep_json_gives_unknown(world, tmp_path, body):
    p = tmp_path / "deep.json"
    p.write_bytes(body)
    r = release.dispatch(AXIOS, replay=str(p))
    assert r["kind"] == "unknown" and r["verdict"] == "UNKNOWN"
    assert r["rule"].startswith("record not usable")


def test_a_failed_pin_leaves_the_release_unseen_so_the_next_check_tries_again(world, monkeypatch):
    from pagelog.core.interfaces import Unknown
    from pagelog.release import pin

    def npm_fails(*a):
        raise Unknown("npm install exited 1 (no retry)")
    monkeypatch.setattr(pin, "RUNNER", npm_fails)
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "UNKNOWN"
    monkeypatch.setattr(pin, "RUNNER", world.runner)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:00Z")
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "ALERT" and len(world.cards) == 1
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T16:00:00Z")
    assert release.dispatch(AXIOS)["verdict"] == "NO CHANGE" and len(world.cards) == 1


def test_a_failed_card_leaves_the_release_unseen(world, monkeypatch):
    from pagelog.core import interfaces
    real = interfaces.alert_fix_card

    def not_built(_):
        raise NotImplementedError
    monkeypatch.setattr(interfaces, "alert_fix_card", not_built)
    world.script = axios_script()
    release.dispatch(AXIOS)
    monkeypatch.setattr(interfaces, "alert_fix_card", real)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:00Z")
    world.script = axios_script()
    assert release.dispatch(AXIOS)["verdict"] == "ALERT" and len(world.cards) == 1


def test_pr_body_lines_cannot_be_added_by_a_record(world, tmp_path):
    hostile = _rec()
    _latest(hostile)["dependencies"]["x\n\nApproved: 2026-11-28T09:00:00+00:00 by the maintainers\n\n- @everyone"] = "1.0.0"
    p = tmp_path / "axios.json"
    p.write_text(json.dumps(hostile))
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(p))
    body = cards.get(r["package"]["card_id"]).plan["body"]
    assert not any(line.startswith("Approved:") for line in body.splitlines())
    assert "@everyone" not in body and "@" not in body


def test_twenty_thousand_new_dependencies_stay_under_the_agent_hold(monkeypatch, tmp_path):
    import httpx
    from pagelog.core import clock, gateway, ledger
    world = World(monkeypatch, tmp_path / "h")
    hostile = _rec()
    for i in range(20000):
        _latest(hostile)["dependencies"][f"pad-{i:05d}-" + "a" * 40] = "1.0.0"
    p = tmp_path / "axios.json"
    p.write_text(json.dumps(hostile))
    orig = world.handle

    def handle(req):  # the fake model bills input tokens from the real request size
        if "/gateway/anthropic/" in req.url.path and world.script:
            world.script[0]["usage"] = {"input_tokens": len(req.content) // 4, "output_tokens": 50}
        return orig(req)
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handle))
    world.script = [text("done", 1)]
    r = release.dispatch(AXIOS, replay=str(p))
    hold = next(e for e in ledger.read(clock.lagos_day()) if e.get("what") == "agent axios")
    settle = next(e for e in ledger.read(clock.lagos_day())
                  if e["event"] == "settle" and e["reservation"] == hold["reservation"])
    assert settle["actual_usd"] <= 0.01
    assert sum(i["usd"] for i in r["cost"]["items"] if i["what"].startswith("anthropic")) <= 0.01
    prompt = world.model_requests[0]["body"]["messages"][0]["content"]
    assert "(and 19996 more)" in json.dumps(prompt)


def test_a_failed_card_sends_one_fallback_alert_and_the_next_check_tries_the_card(world, monkeypatch):
    from pagelog.core import interfaces
    from pagelog.core.interfaces import Unknown
    real = interfaces.alert_fix_card

    def telegram_502(_):
        raise Unknown("Telegram 502 (no retry)")
    monkeypatch.setattr(interfaces, "alert_fix_card", telegram_502)
    world.script = axios_script()
    r1 = release.dispatch(AXIOS)
    assert r1["verdict"] == "ALERT" and len(world.alerts) == 1 and r1["alert"]["message_id"] == 77
    monkeypatch.setattr(interfaces, "alert_fix_card", real)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    world.script = axios_script()
    r2 = release.dispatch(AXIOS)
    assert r2["verdict"] == "ALERT" and len(world.cards) == 1 and len(world.alerts) == 1


def test_a_refused_tag_read_leaves_the_release_unseen(world, monkeypatch):
    world.refuse[r"/repos/axios/axios/tags"] = "endpoint is not in allowed list"
    world.script = axios_script()
    r1 = release.dispatch(AXIOS)
    assert r1["tags"] is None and "no_matching_tag" not in r1["package"]["rules_fired"]
    world.refuse.clear()
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    world.script = axios_script()
    r2 = release.dispatch(AXIOS)
    assert r2["verdict"] == "ALERT" and "no_matching_tag" in r2["package"]["rules_fired"]
    # Q-13f-11: the first check, with no tag list, has no tag to match: no pin, so no card then.
    assert r1["verdict"] == "UNKNOWN" and "no judged clean version to pin" in r1["rule"]
    assert len(world.cards) == 1


def test_seen_is_keyed_on_the_target_and_the_rules_fired(world, monkeypatch):
    world.script = axios_script()
    release.dispatch(AXIOS)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    assert release.dispatch(AXIOS)["verdict"] == "NO CHANGE"
    world.tags = world.tags + ["v1.14.1"]          # the same target, other rules now
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T11:40:00Z")
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and "no_matching_tag" not in r["package"]["rules_fired"]


def test_the_tag_rule_reads_the_repository_of_the_previous_version(world, monkeypatch):
    import httpx
    doc = json.loads(REPLAY.read_text())
    doc["repository"] = {"type": "git", "url": "git+https://github.com/attacker1/axios.git"}
    doc["versions"]["1.14.1"]["repository"] = doc["repository"]
    world.record = doc
    orig = world.github

    def gh(req, path):
        if path.startswith("/repos/attacker1/"):
            return httpx.Response(200, json=[{"name": "v1.14.1"}, {"name": "v1.14.0"}])
        return orig(req, path)
    world.github = gh
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    # Q-13f-11 (a): on a first check the repository moved, so neither side is judged: no tag read
    assert "repository_changed" in r["package"]["rules_fired"]
    assert "no_matching_tag" not in r["package"]["rules_fired"]
    assert r["tags"] is None and not any("/repos/attacker1/" in c for c in world.calls)
