"""S6 budget hook, the six tools, and model calls through the gateway (fake replies)."""
import inspect

import pytest
from agno.exceptions import StopAgentRun

from release_world import axios_script, text, tool_use
from pagelog.core import clock, ledger
from pagelog.release import agent, rules
from release_world import REPLAY

FLAGS = rules.suspect(REPLAY.read_bytes(), ["v1.14.0"])
CTX = {"watch": "axios", "stamp": "20261128T094000Z", "doc": rules.load(REPLAY.read_bytes())}


# ---------- S6: the budget hook as a pure function ----------

def test_budget_keeps_headroom_for_one_more_model_turn():
    turn = 1000 * agent.IN_USD + agent.MAX_TOKENS * agent.OUT_USD   # 0.0003
    assert agent.budget_allows(0.0, 0.002, 1000)
    assert agent.budget_allows(0.01 - 0.002 - turn, 0.002, 1000)
    assert not agent.budget_allows(0.01 - 0.002 - turn + 1e-6, 0.002, 1000)
    assert not agent.budget_allows(0.00971, 0.0, 1000)       # a free tool still needs a turn
    assert agent.budget_allows(0.0, 0.0, 1000, cap_usd=0.0003)
    assert not agent.budget_allows(0.0, 0.0, 1001, cap_usd=0.0003)


def test_hook_refuses_the_over_budget_call_itself_then_stops():
    run = agent.Run("axios", "1.14.1", "axios", "s", cap_usd=0.002)
    hook = agent.make_hook(run)
    called = []
    assert hook("advisory", lambda **a: called.append(a) or "ok", {"version": "1"}) == "ok"
    with pytest.raises(StopAgentRun):
        hook("npm_record", lambda **a: called.append(a) or "ok", {"version": "2"})
    assert called == [{"version": "1"}]                      # the refused tool never ran
    assert run.stopped_early and run.calls[-1]["allowed"] is False


def test_forced_stop_in_a_full_run(world):
    world.script = axios_script()
    out = agent.investigate(FLAGS, {**CTX, "cap_usd": 0.0045})
    assert out["stopped_early"] and out["ran"]
    refused = [c for c in out["tool_calls"] if not c["allowed"]]
    assert len(refused) == 1 and out["tool_calls"][-1] is refused[0]
    assert out["cost_usd"] <= 0.0045
    assert out["cross_check"] == "match"
    assert sum(1 for c in world.calls if "/gateway/anthropic/" in c) == len(out["tool_calls"])


def test_reserve_before_and_settle_after(world):
    world.script = axios_script()
    out = agent.investigate(FLAGS, CTX)
    lines = ledger.read(clock.lagos_day())
    hold = next(e for e in lines if e["event"] == "reserve" and e["what"] == "agent axios")
    settle = next(e for e in lines if e["event"] == "settle" and e["reservation"] == hold["reservation"])
    assert hold["amount_usd"] == agent.CAP_USD
    assert settle["actual_usd"] == pytest.approx(out["cost_usd"])


def test_budget_exhausted_runs_no_model(world, monkeypatch):
    from pagelog.core import config
    config.set_value("day_cap_usd", "0.001")
    world.script = axios_script()
    out = agent.investigate(FLAGS, CTX)
    assert not out["ran"] and out["stopped_early"]
    assert out["found"].startswith("agent not run: budget exhausted, resumes on")
    assert not any("/gateway/anthropic/" in c for c in world.calls)


# ---------- the model call path ----------

def test_model_calls_go_through_the_gateway_with_no_key(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-dummy-not-a-key")
    world.script = axios_script()
    agent.investigate(FLAGS, CTX)
    assert world.model_requests
    for req in world.model_requests:
        h = {k.lower(): v for k, v in req["headers"].items()}
        assert "x-api-key" not in h and "authorization" not in h
        b = req["body"]
        assert b["model"] == "claude-haiku-5-5" and b["max_tokens"] == 400
        assert b["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
        assert sorted(t["name"] for t in b["tools"]) == sorted(agent.TOOLS)


def test_six_read_tools_and_no_merge_box_or_write_tool():
    names = [f.__name__ for f in agent.make_tools(agent.Run("p", "1.0.0", "p", "s"))]
    assert names == list(agent.TOOLS) and len(names) == 6
    for bad in ("merge", "box", "write", "delete", "upload", "pull", "commit", "url", "fetch"):
        assert not any(bad in n for n in names)
    for f in agent.make_tools(agent.Run("p", "1.0.0", "p", "s")):
        assert "url" not in inspect.signature(f).parameters   # no free URL (G20)


def test_tool_call_limit_is_six(world):
    a = agent.build_agent(agent.Run("axios", "1.14.1", "axios", "s"))
    assert a.tool_call_limit == 6 and a.model.retries == 0 and a.telemetry is False


def test_steered_call_is_refused_recorded_and_the_run_goes_on(world):
    world.refuse[r"/repos/other-owner/"] = "endpoint is not in allowed list"
    world.script = [tool_use("repos_using", {"package": "axios", "repo": "other-owner/secret"}, 1),
                    tool_use("advisory", {"package": "axios", "version": "1.14.1"}, 2),
                    text("done", 3)]
    out = agent.investigate(FLAGS, CTX)
    assert [r["layer"] for r in out["refusals"]] == ["our_allow_list"]
    assert out["tool_calls"][0]["result"] == "refused at our_allow_list (no retry)"
    assert out["tool_calls"][1]["allowed"] and out["found"] == "done"
    assert sum(1 for c in world.calls if "other-owner" in c) == 1      # never retried


def test_agent_text_never_says_malicious(world):
    world.script = [text("This is a MALICIOUS release; malicious code", 1)]
    assert "malicious" not in agent.investigate(FLAGS, CTX)["found"].lower()


def test_release_page_once_per_check_and_url_from_code(world):
    world.script = [tool_use("release_page", {}, 1), tool_use("release_page", {}, 2), text("ok", 3)]
    out = agent.investigate(FLAGS, CTX)
    fetches = [c for c in world.calls if c.startswith("POST") and "/gateway/apify/" in c]
    assert len(fetches) == 1 and out["release_copy"] == "20261128T094000Z.release-page.md"
    assert "already tried" in out["tool_calls"][1]["result"]


def test_bad_tool_arguments_are_refused_by_code(world):
    world.script = [tool_use("npm_record", {"package": "../../x", "version": "1.0.0"}, 1),
                    tool_use("github_tags", {"repo": "a/../../user", "prefix": ""}, 2),
                    text("ok", 3)]
    out = agent.investigate(FLAGS, CTX)
    assert all(c["result"].startswith("not allowed") for c in out["tool_calls"])
    assert not any("/gateway/apify/" in c or "/tags" in c for c in world.calls)


def test_first_model_turn_over_the_hold_runs_no_model(world):
    big = [{**FLAGS[0], "evidence": ["e" * 100] * 5}]
    out = agent.investigate(big, {**CTX, "cap_usd": 0.0004})   # below FIXED_TOKENS + 400 out
    assert not out["ran"] and out["stopped_early"]
    assert out["found"].startswith("agent not run: the first model turn would pass")
    assert not any("/gateway/anthropic/" in c for c in world.calls)


def test_a_model_that_never_stops_calling_tools_is_bounded_and_under_the_hold(world):
    """B1: agno 3.2.1 calls the model again past tool_call_limit and skips the hook there."""
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(60)]
    for m in world.script:
        m["usage"] = {"input_tokens": 6000, "output_tokens": 300}
    out = agent.investigate(FLAGS, CTX)
    assert len(world.model_requests) <= agent.MAX_MODEL_REQUESTS == agent.TOOL_CALL_LIMIT + 1
    assert sum(1 for c in out["tool_calls"] if c["allowed"]) <= agent.TOOL_CALL_LIMIT
    assert out["cost_usd"] <= agent.CAP_USD and out["stopped_early"]
    settle = [e for e in ledger.read(clock.lagos_day()) if e["event"] == "settle"][-1]
    assert settle["actual_usd"] <= agent.CAP_USD


def test_each_model_request_is_checked_against_the_hold(world):
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(6)]
    for m in world.script:
        m["usage"] = {"input_tokens": 30000, "output_tokens": 300}   # USD 0.00315 a turn
    # A turn cannot report more input tokens than the request had bytes, so the first request
    # must be big enough: many flags make a long prompt.
    big = [{**FLAGS[0], "rule": f"{FLAGS[0]['rule']}_{i}"} for i in range(600)]
    out = agent.investigate(big, CTX)
    assert out["cost_usd"] <= agent.CAP_USD and out["stopped_early"]
    assert len(world.model_requests) == 2
    assert len(out["tool_calls"]) < agent.TOOL_CALL_LIMIT           # not the tool-call limit
    assert out["found"].startswith("agent stopped at its cap")      # the budget pre-check stopped it


def test_a_turn_with_more_input_tokens_than_bytes_sent_is_not_reported(world):
    """The old impossible case: a 3 KB prompt cannot have 30000 input tokens a turn."""
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(6)]
    for m in world.script:
        m["usage"] = {"input_tokens": 30000, "output_tokens": 300}
    out = agent.investigate(FLAGS, CTX)
    assert len(world.model_requests) == 1 and out["stopped_early"]
    assert out["cost_usd"] <= agent.CAP_USD
    settle = [e for e in ledger.read(clock.lagos_day()) if e["event"] == "settle"][-1]
    assert settle["actual_usd"] == agent.CAP_USD


def test_a_failed_release_page_is_never_fetched_again(world):
    world.refuse[r"/gateway/apify/.*runs"] = "endpoint is not in allowed list"
    world.script = [tool_use("release_page", {}, 1), tool_use("release_page", {}, 2), text("ok", 3)]
    out = agent.investigate(FLAGS, CTX)
    assert sum(1 for c in world.calls if c.startswith("POST") and "/gateway/apify/" in c) == 1
    assert "already tried" in out["tool_calls"][1]["result"]


@pytest.mark.parametrize("word", ["mal\u200bicious", "m\u0430licious", "MAL\u0406CIOUS",
                                  "\uff4d\uff41licious", "mal\u00adicious", "malic\u0456\u043eus"])
def test_claim_rule_catches_hidden_and_look_alike_spellings(word):
    assert "malicious" not in agent.claim_safe(f"a {word} release").lower()
    assert "suspect" in agent.claim_safe(f"a {word} release")
