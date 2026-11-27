import json
from pathlib import Path

import pytest

from watch_helpers import CHAT_ID, FIX, REAL_SCORE
from pagelog.core import clock, config, gateway, interfaces, ledger, store

BASE = (FIX / "page_base.md").read_text()
TYPO = BASE.replace("recieve", "receive")


def test_q013_failed_score_keeps_the_old_baseline(world):
    world.page(BASE)
    world.run_check()
    world.page(TYPO)
    world.score_result = None                      # the score call fails
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["kind"] == "page"
    assert "not a change" not in r["rule"].lower()
    assert "hashes differ" in r["rule"]
    assert world.alerts and world.alerts[-1]["verdict"] == "UNKNOWN"
    ptr = json.loads((Path(world.home) / "baseline" / "demo.json").read_text())
    assert ptr["name"].endswith(".copy.md") and ptr["body_sha256"] == r["previous"]["body_sha256"]
    # the change is not lost: with a working scorer the next check still sees it
    world.score_result = 1
    r2 = world.run_check()[0]
    assert r2["verdict"] == "REVIEW"
    assert r2["previous"]["body_sha256"] == r["previous"]["body_sha256"]
    assert world.run_check()[0]["verdict"] == "NO CHANGE"   # now the baseline moved


def test_no_score_but_code_rule_still_decides(world):
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("$20", "$30"))
    world.score_result = None
    r = world.run_check()[0]
    assert r["verdict"] == "ALERT" and "score missing" in r["rule"]


def test_npm_watch_goes_to_the_release_flow(world, monkeypatch):
    from pagelog.core import interfaces
    sent = []
    monkeypatch.setattr(interfaces, "release_dispatch",
                        lambda w, replay=None: sent.append(w.slug) or {"watch": w.slug})
    config.set_value("watch.axios.slug", "axios")
    config.set_value("watch.axios.kind", "npm")
    config.set_value("watch.axios.npm_package", "axios")
    world.page(BASE)
    out = world.run_check(None)
    assert sent == ["axios"] and "demo" in [r["watch"] for r in out]


def test_spend_goes_through_reserve_and_failed_checks_count(world):
    world.apify_403 = "endpoint is not in allowed list"
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN"
    assert r["refusals"][0]["layer"] == "our_allow_list" and world.apify_calls == 1  # no retry
    events = [e["event"] for e in world.ledger()]
    assert "reserve" in events and "settle" in events
    settle = next(e for e in world.ledger() if e["event"] == "settle")
    assert settle["actual_usd"] == 0.002 and r["cost"]["total"] == 0.002


def test_apify_cost_is_read_from_charged_events(world):
    world.page(BASE)
    r = world.run_check()[0]
    assert r["cost"]["total"] == 0.00005


def test_daily_cap_stops_the_job_with_a_ledger_line(world):
    config.set_value("day_cap_usd", "0.001")
    world.page(BASE)
    assert world.run_check() == []
    assert world.apify_calls == 0
    skipped = [e for e in world.ledger() if e["event"] == "check_skipped"]
    assert skipped and skipped[0]["what"].startswith("budget exhausted, resumes on ")


def test_non_final_run_is_unknown_and_keeps_ids(world, monkeypatch):
    from pagelog.watch import fetching
    monkeypatch.setattr(fetching, "SLEEP", lambda s: None, raising=False)
    world.run = {"data": {"id": "R1", "defaultDatasetId": "D1", "status": "RUNNING"}}
    world.reads = [[], [], [], []]       # the dataset stays empty
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["apify_run"] == "R1" and r["apify_dataset"] == "D1"
    assert world.apify_calls == 5        # one POST, then 4 dataset reads (TC88)
    assert any(e["event"] == "fetch_pending" and e["dataset_id"] == "D1" for e in world.ledger())


def test_box_sha1_mismatch_is_not_verified_and_baseline_stays(world):
    world.page(BASE)
    world.run_check()
    store.BOX = store.MemoryBox(corrupt=True)
    world.page(BASE.replace("$20", "$30"))
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and "not verified" in r["rule"] and r["kind"] == "unknown"
    store.BOX = store.MemoryBox()
    world.score_result = 0
    assert world.run_check()[0]["verdict"] == "ALERT"   # compared with the first copy


def test_alert_not_built_does_not_crash_and_job_writes_no_alert_line(world, monkeypatch):
    def not_built(rcpt):
        raise NotImplementedError("pagelog.alert.send is not built yet")
    monkeypatch.setattr(interfaces, "alert_send", not_built)
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("$20", "$30"))
    r = world.run_check()[0]
    assert r["verdict"] == "ALERT" and r["alert"] is None
    assert not any(e["event"] == "alert_not_sent" for e in world.ledger())  # the alert module owns it


def test_only_alert_and_unknown_are_sent(world):
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("Five judges", "Six judges"))
    world.score_result = 1
    assert world.run_check()[0]["verdict"] == "REVIEW" and not world.alerts


def test_receipt_is_written_to_box_and_cache(world):
    world.page(BASE)
    r = world.run_check()[0]
    assert f"pagelog-evidence/demo/{r['stamp']}.json" in store.BOX.files
    assert store.list_receipts(1)[0]["id"] == r["id"]
    assert CHAT_ID not in json.dumps(r) and CHAT_ID not in json.dumps(world.ledger())


def test_replay_uses_a_saved_body_and_no_fetch(world, tmp_path):
    f = tmp_path / "saved.md"
    f.write_text(BASE)
    r = world.run_check(replay=str(f))[0]
    assert r["replay"] is True and world.apify_calls == 0 and r["verdict"] == "FIRST COPY"


def test_unknown_watch_id_is_an_error(world):
    with pytest.raises(ValueError):
        world.run_check("nope")


def _scorer_world(monkeypatch, content, usage):
    import httpx
    reply = {"choices": [{"message": {"content": content}}], "model": "routed", "provider": "p",
             "usage": usage}
    seen = {}

    def handler(req):
        if req.url.path.endswith("/gateway/list"):
            return httpx.Response(200, json=json.loads((FIX.parent / "05a" / "gateway_list.json").read_text()))
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=reply)
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handler))
    return seen


def test_real_scorer_reads_cost_and_settles(world, monkeypatch):
    seen = _scorer_world(monkeypatch, json.dumps({"score": 2, "reason": "price"}),
                         {"prompt_tokens": 9, "completion_tokens": 3, "cost": 0.00004})
    out = REAL_SCORE({"url": "u", "removed": ["a"], "added": ["b"]})
    assert out["score"] == 2 and out["cost_usd"] == 0.00004 and out["model"] == "routed"
    assert seen["body"]["model"] == "typesafe/jev-router" and seen["body"]["max_tokens"] == 300
    assert next(e for e in world.ledger() if e["event"] == "settle")["actual_usd"] == 0.00004


def test_real_scorer_bad_reply_gives_no_score_and_keeps_the_hold(world, monkeypatch):
    _scorer_world(monkeypatch, "not json", {})
    out = REAL_SCORE({"url": "u", "removed": [], "added": []})
    assert out["score"] is None and out["error"] and out["cost_usd"] == 0.001


def test_one_watch_failing_gives_unknown_and_the_job_goes_on(world, monkeypatch):
    from pagelog.watch import job
    config.set_value("watch.other.slug", "other")
    config.set_value("watch.other.url", "https://example.test/o")
    real = job._check_one

    def boom(w, replay, run):
        if w.slug == "demo":
            raise RuntimeError("bug")
        return real(w, replay, run)
    monkeypatch.setattr(job, "_check_one", boom)
    world.page(BASE)
    out = world.run_check(None)
    assert [(r["watch"], r["verdict"]) for r in out] == [("demo", "UNKNOWN"), ("other", "FIRST COPY")]
    assert "check failed: RuntimeError" in out[0]["rule"]


def test_section_markers_go_into_the_copy_header(world):
    config.set_value("watch.demo.section_start", 'Pri"cing')
    config.set_value("watch.demo.section_end", "Azure")
    world.page(BASE)
    r = world.run_check()[0]
    head = store.read_cache("demo", r["copy_filename"]).decode().split("-->")[0]
    assert 'section_start: "Pri\\"cing"' in head and 'section_end: "Azure"' in head
    assert head.index("section_end") < head.index("body_sha256")


def test_no_section_no_header_lines(world):
    world.page(BASE)
    r = world.run_check()[0]
    head = store.read_cache("demo", r["copy_filename"]).decode().split("-->")[0]
    assert "section_" not in head and "fetch_status: 200" in head


def test_replay_makes_no_score_call_never_moves_the_baseline_and_is_labelled(world, tmp_path):
    world.page(BASE)
    world.run_check()
    ptr = (Path(world.home) / "baseline" / "demo.json").read_text()
    f = tmp_path / "saved.md"
    f.write_text(TYPO)
    r = world.run_check(replay=str(f))[0]
    assert r["replay"] is True and not world.score_calls and r["verdict"] == "UNKNOWN"
    assert (Path(world.home) / "baseline" / "demo.json").read_text() == ptr
    head = store.read_cache("demo", r["copy_filename"]).decode().split("-->")[0]
    assert "replay: true" in head and "fetch_status" not in head
    f.write_text(BASE.replace("$20", "$30"))
    assert world.run_check(replay=str(f))[0]["verdict"] == "ALERT"   # code rules still decide
    assert not world.score_calls


@pytest.mark.parametrize("damage", ["delete", "corrupt"])
def test_lost_previous_copy_becomes_a_new_baseline(world, damage):
    world.page(BASE)
    first = world.run_check()[0]
    p = Path(world.home) / "cache" / "demo" / first["copy_filename"]
    p.unlink() if damage == "delete" else p.write_bytes(b"damaged")
    world.page(TYPO)
    r = world.run_check()[0]
    assert r["verdict"] == "FIRST COPY" and r["rule"] == "previous copy missing from the cache; new baseline"
    assert any(e["event"] == "baseline_lost" for e in world.ledger())
    assert json.loads((Path(world.home) / "baseline" / "demo.json").read_text())["name"] == r["copy_filename"]
    assert world.run_check()[0]["verdict"] == "NO CHANGE"   # no repeat UNKNOWN


def test_score_failure_reason_is_in_the_rule_text(world):
    world.page(BASE)
    world.run_check()
    world.page(TYPO)
    world.score_result = None
    r = world.run_check()[0]
    assert "score missing: scorer timeout" in r["rule"]
    assert r["alert"]["prefix"] == r["hashes"]["file_sha256"]["value"][:16]   # stored as alert.send returned


def test_minimum_body_length_is_one_constant(world, monkeypatch):
    from pagelog.watch import fetching
    monkeypatch.setattr(fetching, "MIN_BODY_CHARS", 50)
    world.page("too short")
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["rule"] == "page too short: 8 chars"


def test_navigation_link_text_edit_goes_to_the_scorer(world):
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("[Docs]", "[Documentation]"))
    world.score_result = 0
    r = world.run_check()[0]
    assert world.score_calls and r["verdict"] == "IGNORED"


def test_write_failure_after_the_alert_sends_no_second_alert(world, monkeypatch):
    from pagelog.core import receipt
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("$20", "$30"))
    real, calls = receipt.write, {"n": 0}

    def boom(r):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real(r)
    monkeypatch.setattr(receipt, "write", boom)
    out = world.run_check()
    assert len(world.alerts) == 1 and [r["verdict"] for r in out] == ["ALERT"]
    line = next(e for e in world.ledger() if e["event"] == "receipt_not_written")
    assert line["what"] == "OSError" and line["message_id"] == 7 and line["id"] == out[0]["id"]


def test_error_after_the_alert_is_check_failed_only(world, monkeypatch):
    from pagelog.watch import job
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("$20", "$30"))
    monkeypatch.setattr(job, "_finish", lambda r, run: (job._tell(r, run), (_ for _ in ()).throw(RuntimeError("x")))[1])
    assert world.run_check() == []
    assert len(world.alerts) == 1
    assert any(e["event"] == "check_failed" for e in world.ledger())
