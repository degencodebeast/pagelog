"""13l (TC91), cause A: at the tool limit the agent still gives a finding. The last model request
that MAX_MODEL_REQUESTS allows goes out with tool_choice "none", so the model must answer.

The fake model acts like the real one in the rehearsal of 2026-11-28 (receipt
pagelog-rehearsal-harmless/20261127T231203Z): it asks for one more tool while it may, and it
answers in text only when tool_choice is "none"."""
from release_world import text, tool_use
from pagelog.release import agent, rules
from release_world import REPLAY

FLAGS = rules.suspect(REPLAY.read_bytes(), ["v1.14.0"])
CTX = {"watch": "axios", "stamp": "20261128T094000Z", "doc": rules.load(REPLAY.read_bytes())}

# The rehearsal call order, by tool name, on the axios fixture.
REHEARSAL = [("npm_record", {"package": "axios", "version": "1.14.1"}),
             ("npm_record", {"package": "axios", "version": "1.14.0"}),
             ("advisory", {"package": "axios", "version": "1.14.1"}),
             ("release_page", {}),
             ("repos_using", {"package": "axios"}),
             ("npm_record", {"package": "axios", "version": "1.13.6"})]
FINDING = "Checked 1.14.1 and 1.14.0 records, OSV, the release page and the demo lockfile."


RUN_USD = 0.00005   # the Apify cost of one run in the rehearsal receipt


def choices(world):
    return [r["body"].get("tool_choice", {}).get("type") for r in world.model_requests]


def forced(answer):
    """A fake turn: text when tool_choice is "none", else the scripted tool turn."""
    return lambda n: lambda body: (text(FINDING, n) if (body.get("tool_choice") or {}).get("type")
                                   == "none" else answer(n))


def rehearsal_model():
    def reply(n):
        def answer(body):
            if (body.get("tool_choice") or {}).get("type") == "none":
                return text(FINDING, n)
            name, args = REHEARSAL[n - 1] if n <= len(REHEARSAL) else ("saved_record", {"package": "axios"})
            return tool_use(name, args, n)
        return answer
    return [reply(n) for n in range(1, 60)]


def test_a_replay_of_the_rehearsal_calls_gives_a_finding(world):
    world.script, world.apify_usd = rehearsal_model(), RUN_USD
    out = agent.investigate(FLAGS, CTX)
    assert [c["tool"] for c in out["tool_calls"] if c.get("allowed")] == [n for n, _ in REHEARSAL]
    assert out["found"] == FINDING
    assert out["cross_check"] == "match"
    assert out["stop"] == "tool_limit" and out["stopped_early"]   # Q-13l-1 (a)


def test_only_the_last_allowed_model_request_forbids_tools(world):
    world.script, world.apify_usd = rehearsal_model(), RUN_USD
    agent.investigate(FLAGS, CTX)
    choices = [r["body"].get("tool_choice", {}).get("type") for r in world.model_requests]
    assert len(choices) == agent.MAX_MODEL_REQUESTS
    assert choices == ["auto"] * (agent.MAX_MODEL_REQUESTS - 1) + ["none"]


def two_tools(n):
    """A turn with two tool calls (a fake that ignores disable_parallel_tool_use)."""
    one, two = (tool_use("saved_record", {"package": "axios"}, 2 * n + k) for k in (0, 1))
    return {**one, "id": f"msg_{n}", "content": one["content"] + two["content"],
            "usage": {"input_tokens": 600 * n, "output_tokens": 60}}


def test_the_allowed_call_count_trigger_comes_first(world):
    # Q-13l-4, trigger 1: 6 allowed calls after 3 requests; request 4 forbids tools.
    world.script = [forced(two_tools)(n) for n in range(1, 60)]
    out = agent.investigate(FLAGS, CTX)
    assert sum(1 for c in out["tool_calls"] if c.get("allowed")) == agent.TOOL_CALL_LIMIT
    assert choices(world) == ["auto"] * 3 + ["none"]
    assert out["found"] == FINDING and out["stop"] == "tool_limit" and out["stopped_early"]


def test_the_last_request_trigger_with_fewer_allowed_calls(world):
    # Q-13l-4, trigger 2: agno answers a call to an unknown tool itself (agno/models/base.py
    # 2066-2074), so it never reaches the hook; request 7 comes with 3 allowed calls and still
    # forbids tools.
    bad = [("no_such_tool", {})] * 3
    good = [("saved_record", {"package": "axios"})] * 3
    script = bad + good
    world.script = [forced(lambda n: tool_use(*script[n - 1], n) if n <= len(script)
                           else tool_use("saved_record", {"package": "axios"}, n))(n)
                    for n in range(1, 60)]
    out = agent.investigate(FLAGS, CTX)
    assert sum(1 for c in out["tool_calls"] if c.get("allowed")) == 3
    assert choices(world) == ["auto"] * (agent.MAX_MODEL_REQUESTS - 1) + ["none"]
    assert out["found"] == FINDING and out["stop"] == "tool_limit" and out["stopped_early"]
