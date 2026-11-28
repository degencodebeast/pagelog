"""06e Q-06e-11 (b), a pinning test: "stopped at its limit" goes on the card only for a run
that the tool limit stopped, and every such run had exactly TOOL_CALL_LIMIT allowed tool calls.
This pins the stop wiring as it is; the template itself does not check the count (13l)."""
import pytest

from release_world import axios_script, tool_use
from pagelog.alert import templates
from pagelog.release import agent, rules
from release_world import REPLAY

FLAGS = rules.suspect(REPLAY.read_bytes(), ["v1.14.0"])
CTX = {"watch": "axios", "stamp": "20261128T094000Z", "doc": rules.load(REPLAY.read_bytes())}
LIMIT = "stopped at its limit"


def card(out):
    r = {"id": "axios/1", "verdict": "ALERT", "refusals": [], "tool_calls": out["tool_calls"],
         "package": {"name": "axios", "good": "1.14.0", "bad": "1.14.1",
                     "rules_fired": ["new_dependency"], "stopped_early": out["stopped_early"]}}
    return templates.fix_card(r, out["found"], None, out["stop"])


SCRIPTS = {
    "the model never stops calling tools": lambda w: [
        tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(60)],
    "refused and bad tool calls still count": lambda w: (
        w.refuse.__setitem__(r"/repos/other-owner/", "endpoint is not in allowed list") or
        [tool_use("repos_using", {"package": "axios", "repo": "other-owner/x"}, 1),
         tool_use("npm_record", {"package": "../../x", "version": "1.0.0"}, 2)]
        + [tool_use("saved_record", {"package": "axios"}, i + 3) for i in range(60)]),
}


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_tool_limit_stop_always_has_the_full_tool_call_count(world, monkeypatch, name):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    world.script = SCRIPTS[name](world)
    out = agent.investigate(FLAGS, CTX)
    allowed = sum(1 for c in out["tool_calls"] if c["allowed"])
    assert out["stop"] == "tool_limit" and allowed == agent.TOOL_CALL_LIMIT
    text = card(out)
    assert f"{agent.TOOL_CALL_LIMIT} tool calls" in text
    assert LIMIT not in text or out["found"]   # with no finding the card says "found nothing more"


@pytest.mark.parametrize("cap,usage", [(0.0045, None), (agent.CAP_USD, 30000)])
def test_a_cost_cap_stop_never_says_stopped_at_its_limit(world, monkeypatch, cap, usage):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    world.script = axios_script()   # with cap 0.0045 the budget hook refuses a paid tool
    flags = FLAGS
    if usage:   # the model request pre-check refuses the second request
        world.script = [tool_use("saved_record", {"package": "axios"}, i + 1) for i in range(6)]
        for m in world.script:
            m["usage"] = {"input_tokens": usage, "output_tokens": 300}
        flags = [{**FLAGS[0], "rule": f"{FLAGS[0]['rule']}_{i}"} for i in range(600)]
    out = agent.investigate(flags, {**CTX, "cap_usd": cap})
    assert out["stop"] == "cost_cap"
    assert LIMIT not in card(out)


def test_the_card_shows_the_limit_sentence_only_for_tool_limit():
    out = {"tool_calls": [{"allowed": True}] * agent.TOOL_CALL_LIMIT, "stopped_early": True,
           "found": "a finding"}
    for stop in (None, "cost_cap", "budget", "failed"):
        assert LIMIT not in card({**out, "stop": stop})
    assert f"The agent {LIMIT} of {agent.TOOL_CALL_LIMIT} tool calls." in \
        card({**out, "stop": "tool_limit"})
