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


# ---------- model token counts ----------

from release_world import tool_use          # noqa: E402
from pagelog.release import agent, rules    # noqa: E402

FLAGS = rules.suspect(REPLAY.read_bytes(), ["v1.14.0"])
CTX = {"watch": "axios", "stamp": "20261128T094000Z", "doc": rules.load(REPLAY.read_bytes())}


SENT = json.dumps({"max_tokens": 400, "pad": "x" * 1000}).encode()


def run_with(usage):
    run = agent.Run(package="axios", version="1.14.1", watch="axios", stamp="s")
    sent = SENT
    run.note_usage(json.dumps({"usage": usage}).encode(), sent)
    return run, len(sent)


def test_release_cost_normal_token_counts_price_as_before():
    run, _ = run_with({"input_tokens": 600, "output_tokens": 50})
    assert not run.usage_bad and run.model_calls == 1
    assert run.model_usd() == 600 * agent.IN_USD + 50 * agent.OUT_USD


@pytest.mark.parametrize("bad", [-5, 1e300, 10 ** 300, "abc", float("nan"), True, 2.5])
@pytest.mark.parametrize("key", ["input_tokens", "output_tokens", "cache_read_input_tokens"])
def test_release_cost_a_bad_token_count_is_not_reported_and_never_raises(key, bad):
    run, _ = run_with({"input_tokens": 10, "output_tokens": 5, key: bad})
    assert run.usage_bad and run.spent() == run.cap_usd == 0.01
    assert run.tokens_in == run.tokens_out == 0 and run.model_calls == 1


def test_release_cost_a_usage_that_is_not_an_object_is_not_reported():
    run, _ = run_with("lots")
    assert run.usage_bad and run.spent() == 0.01


def test_release_cost_each_limit_is_inclusive():
    run, size = run_with({"input_tokens": 0, "output_tokens": 400})            # at max_tokens
    assert not run.usage_bad and run.tokens_out == 400
    run, size = run_with({"input_tokens": 0, "output_tokens": 401})
    assert run.usage_bad
    sent_len = len(SENT)
    run, _ = run_with({"input_tokens": sent_len, "output_tokens": 1})          # at the bytes sent
    assert not run.usage_bad and run.tokens_in == sent_len
    run, _ = run_with({"input_tokens": sent_len - 10, "cache_read_input_tokens": 11,
                       "output_tokens": 1})                                    # the three input keys add up
    assert run.usage_bad


def test_release_cost_the_hold_counts_whole_even_after_apify_items():
    run, _ = run_with({"input_tokens": 10 ** 300, "output_tokens": 1})
    run.cost_items.append({"what": "apify npm_record", "usd": 0.002})
    assert run.spent() == pytest.approx(0.01) and run.model_usd() == pytest.approx(0.008)


@pytest.mark.parametrize("usage", [{"input_tokens": 10 ** 300, "output_tokens": 50},
                                   {"input_tokens": 600, "output_tokens": 10 ** 300},
                                   {"input_tokens": -1, "output_tokens": 50}])
def test_release_cost_an_impossible_turn_settles_the_investigation_at_the_hold(
        monkeypatch, tmp_path, usage):
    world = World(monkeypatch, tmp_path)
    world.script = [{**m, "usage": usage} for m in axios_script()]
    out = agent.investigate(FLAGS, CTX)
    settles = [s for s in holds_and_settles() if s[0].startswith("agent ")]
    assert settles == [("agent axios", 0.01, 0.01)]
    assert out["cost_usd"] == 0.01 and out["stopped_early"]


# ---------- the cap of one run inside an investigation ----------

def tool_world(monkeypatch, tmp_path, left, counts):
    world = World(monkeypatch, tmp_path)
    charge(world, counts)
    run = agent.Run("axios", "1.14.1", "axios", "s")
    run.cost_items.append({"what": "earlier spend", "usd": round(run.cap_usd - left, 8)})
    tools = {f.__name__: f for f in agent.make_tools(run)}
    return world, run, tools


def apify_posts(world):
    return [c for c in world.calls if c.startswith("POST") and "/gateway/apify/" in c]


def test_release_cost_a_run_in_an_investigation_is_capped_by_what_the_hold_has_left(monkeypatch, tmp_path):
    world, run, tools = tool_world(monkeypatch, tmp_path, 0.004, {"fetch": 3})   # prices at 0.0045
    tools["npm_record"](package="axios", version="1.14.1")
    assert "maxTotalChargeUsd=0.004&" in apify_posts(world)[0]
    assert run.cost_items[-1] == {"what": "apify npm_record", "usd": HOLD}         # above its cap: the hold


def test_release_cost_a_run_that_fits_its_cap_keeps_its_real_cost(monkeypatch, tmp_path):
    world, run, tools = tool_world(monkeypatch, tmp_path, 0.004, {"apify-actor-start": 1, "fetch": 1})
    tools["npm_record"](package="axios", version="1.14.1")
    assert run.cost_items[-1]["usd"] == 0.00155


def test_release_cost_a_big_hold_still_sends_the_usual_cap(monkeypatch, tmp_path):
    world, run, tools = tool_world(monkeypatch, tmp_path, 0.01, {"fetch": 1})
    tools["npm_record"](package="axios", version="1.14.1")
    assert "maxTotalChargeUsd=0.01&" in apify_posts(world)[0]                     # min(0.05, what is left)


def test_release_cost_a_hold_below_the_cheapest_run_refuses_with_no_gateway_call(monkeypatch, tmp_path):
    world, run, tools = tool_world(monkeypatch, tmp_path, 0.001, {"fetch": 1})
    before = len(world.calls)
    out = tools["npm_record"](package="axios", version="1.14.1")
    assert "no Apify run" in out and len(world.calls) == before and not apify_posts(world)
    assert [i for i in run.cost_items if i["what"].startswith("apify")] == []     # nothing was spent
    assert agent.MIN_RUN_USD == HOLD


def test_release_cost_a_hold_of_less_than_the_run_hold_refuses_with_no_gateway_call(monkeypatch, tmp_path):
    world, run, tools = tool_world(monkeypatch, tmp_path, 0.0019, {"fetch": 1})
    out = tools["npm_record"](package="axios", version="1.14.1")
    assert "no Apify run" in out and not apify_posts(world)
    world, run, tools = tool_world(monkeypatch, tmp_path / "b", 0.002, {"fetch": 1})   # exactly the hold
    tools["npm_record"](package="axios", version="1.14.1")
    assert len(apify_posts(world)) == 1 and "maxTotalChargeUsd=0.002&" in apify_posts(world)[0]


# ---------- the usage of a 200 reply ----------

@pytest.mark.parametrize("reply", [b'{"usage": null}', b'{"usage": []}', b'{"content": []}',
                                   b"not json", b"[1, 2]", b'{"usage": {}}',
                                   b'{"usage": {"input_tokens": 5}}'])
def test_release_cost_a_200_reply_without_usable_usage_is_not_reported(reply):
    run = agent.Run("axios", "1.14.1", "axios", "s")
    run.note_usage(reply, SENT)
    assert run.usage_bad and run.spent() == 0.01 and run.model_calls == 1


def test_release_cost_a_reply_that_is_not_a_200_costs_nothing():
    run = agent.Run("axios", "1.14.1", "axios", "s")
    run.note_usage(b"not json", SENT, ok=False)
    assert not run.usage_bad and run.spent() == 0.0 and run.model_calls == 1


def test_release_cost_a_big_request_with_the_most_input_tokens_it_may_report_stays_under_the_hold(
        monkeypatch, tmp_path):
    """The transport estimates 1 token a byte, the same bound note_usage accepts."""
    import httpx
    from pagelog.core import gateway
    world = World(monkeypatch, tmp_path)
    world.script = [text("done", 1)]
    world.script[0]["usage"] = {"input_tokens": 0, "output_tokens": 1}
    original = world.handle

    def handle(req):
        if "/gateway/anthropic/" in req.url.path:
            world.script[0]["usage"]["input_tokens"] = len(req.content) - 50
        return original(req)
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handle))
    big = [{**FLAGS[0], "rule": f"{FLAGS[0]['rule']}_{i}"} for i in range(1500)]
    agent.investigate(big, CTX)
    settle = [s for s in holds_and_settles() if s[0].startswith("agent ")]
    assert len(settle) == 1 and settle[0][2] <= 0.01


@pytest.mark.parametrize("cache", [{}, {"cache_creation_input_tokens": None, "cache_read_input_tokens": None}])
def test_release_cost_the_cache_counts_are_optional(cache):
    run, _ = run_with({"input_tokens": 600, "output_tokens": 50, **cache})
    assert not run.usage_bad and run.model_calls == 1
    assert (run.tokens_in, run.tokens_out) == (600, 50)
    assert run.spent() == 600 * agent.IN_USD + 50 * agent.OUT_USD
