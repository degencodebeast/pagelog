"""06e (TC91): the run records which limit stopped it; the fix card says that reason."""
import pytest
from agno.exceptions import StopAgentRun

from release_world import axios_script, tool_use
from pagelog.core import config
from pagelog.release import agent, rules
from release_world import REPLAY

FLAGS = rules.suspect(REPLAY.read_bytes(), ["v1.14.0"])
CTX = {"watch": "axios", "stamp": "20261128T094000Z", "doc": rules.load(REPLAY.read_bytes())}


def test_the_tool_hook_limit_records_tool_limit():
    run = agent.Run("axios", "1.14.1", "axios", "s")
    hook = agent.make_hook(run)
    for i in range(agent.TOOL_CALL_LIMIT):
        hook("advisory", lambda **a: "ok", {"version": str(i)})
    with pytest.raises(StopAgentRun):
        hook("advisory", lambda **a: "ok", {"version": "7"})
    assert run.stop_reason == "tool_limit"


def test_the_tool_hook_budget_records_cost_cap():
    run = agent.Run("axios", "1.14.1", "axios", "s", cap_usd=0.002)
    hook = agent.make_hook(run)
    hook("advisory", lambda **a: "ok", {"version": "1"})
    with pytest.raises(StopAgentRun):
        hook("npm_record", lambda **a: "ok", {"version": "2"})
    assert run.stop_reason == "cost_cap"


def test_the_model_request_limit_is_the_tool_limit_and_found_stays_empty(world):
    # The rehearsal of 2026-11-28: six tool calls, then the seventh model request was refused.
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(60)]
    out = agent.investigate(FLAGS, CTX)
    assert out["stopped_early"] and out["stop"] == "tool_limit" and out["found"] == ""
    assert sum(1 for c in out["tool_calls"] if c["allowed"]) == agent.TOOL_CALL_LIMIT


def test_the_model_request_budget_records_cost_cap(world):
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(6)]
    for m in world.script:
        m["usage"] = {"input_tokens": 30000, "output_tokens": 300}
    big = [{**FLAGS[0], "rule": f"{FLAGS[0]['rule']}_{i}"} for i in range(600)]
    out = agent.investigate(big, CTX)
    assert out["stop"] == "cost_cap" and out["found"] == ""


def test_a_first_turn_over_the_hold_records_cost_cap(world):
    big = [{**FLAGS[0], "evidence": ["e" * 100] * 5}]
    out = agent.investigate(big, {**CTX, "cap_usd": 0.0004})
    assert not out["ran"] and out["stop"] == "cost_cap" and out["found"] == ""


def test_a_spent_daily_budget_records_budget(world):
    config.set_value("day_cap_usd", "0.001")
    world.script = axios_script()
    out = agent.investigate(FLAGS, CTX)
    assert not out["ran"] and out["stop"] == "budget" and out["found"] == ""


def test_a_run_with_a_finding_has_no_stop(world):
    world.script = axios_script()
    out = agent.investigate(FLAGS, CTX)
    assert out["found"] and out["stop"] is None and not out["stopped_early"]


def test_dispatch_hands_the_stop_reason_to_the_card(world):
    from pagelog import release
    from pagelog.core.interfaces import WatchConfig
    world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(60)]
    release.dispatch(WatchConfig(slug="axios", kind="npm", npm_package="axios"))
    (card,) = world.cards
    assert card["stop"] == "tool_limit" and card["found"] == ""
