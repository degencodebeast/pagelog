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
    assert "already read" in out["tool_calls"][1]["result"]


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
