import json
import math

import httpx
import pytest

from watch_helpers import FIX, REAL_SCORE
from pagelog.core import gateway
from pagelog.watch import fetching

BASE = (FIX / "page_base.md").read_text()
LIST = json.loads((FIX.parent / "05a" / "gateway_list.json").read_text())
GOOD = '{"score": 1, "reason": "r"}'


def _reply(monkeypatch, cost_literal: str, world=None):
    body = ('{"choices": [{"message": {"content": %s}}], "model": "m", "provider": "p", '
            '"usage": {"prompt_tokens": 5, "completion_tokens": 2, "cost": %s}}'
            % (json.dumps(GOOD), cost_literal))

    def handler(req):
        if world and "/gateway/openrouter/" not in req.url.path:
            return world.handle(req)
        if req.url.path.endswith("/gateway/list"):
            return httpx.Response(200, json=LIST)
        return httpx.Response(200, content=body.encode())
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handler))


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "-0.5", '"0.1"', "true", "null"])
def test_cost_values_bad_cost_settles_at_the_hold(world, monkeypatch, literal):
    _reply(monkeypatch, literal)
    out = REAL_SCORE({"url": "u", "removed": ["a"], "added": ["b"]})   # never raises
    assert out["score"] == 1 and out["cost_usd"] == 0.001 and out["cost_reported"] is False
    assert out["usage"]["cost"] is None
    settle = next(e for e in world.ledger() if e["event"] == "settle")
    assert settle["actual_usd"] == 0.001


@pytest.mark.parametrize("literal,value", [("0.00004", 0.00004), ("0", 0.0), ("2", 2.0)])
def test_cost_values_normal_cost_settles_at_the_cost(world, monkeypatch, literal, value):
    _reply(monkeypatch, literal)
    out = REAL_SCORE({"url": "u", "removed": ["a"], "added": ["b"]})
    assert out["cost_usd"] == value and out["cost_reported"] is True
    assert next(e for e in world.ledger() if e["event"] == "settle")["actual_usd"] == value


def test_cost_values_receipt_says_cost_not_reported(world, monkeypatch):
    from pagelog.watch import scoring
    monkeypatch.setattr(scoring, "score", REAL_SCORE)
    _reply(monkeypatch, "NaN", world)
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("Five judges", "Six judges"))
    r = world.run_check()[0]
    assert r["verdict"] == "REVIEW" and "check failed" not in r["rule"]
    assert r["score"]["cost_note"] == "cost not reported" and r["score"]["cost"] == 0.001
    assert "NaN" not in json.dumps(r) and not any(isinstance(v, float) and math.isnan(v)
                                                  for v in r["score"].values() if v is not None)


@pytest.mark.parametrize("value,ok", [(float("nan"), False), (float("inf"), False), (float("-inf"), False),
                                      (-1, False), ("1", False), (True, False), (None, False),
                                      (0.5, True), (0, True)])
def test_cost_values_valid_cost(value, ok):
    assert (fetching.valid_cost(value) is not None) is ok


@pytest.mark.parametrize("counts", [{"apify-actor-start": float("nan")}, {"apify-actor-start": -1},
                                    {"apify-actor-start": True}, {"apify-actor-start": "1"},
                                    {"apify-actor-start": float("inf")}])
def test_cost_values_apify_bad_counts_are_not_a_cost(counts):
    assert fetching.run_cost({"chargedEventCounts": counts}) is None
    assert fetching.run_cost({"chargedEventCounts": {"apify-actor-start": 1}}) == 0.00005


def test_cost_values_apify_bad_run_cost_keeps_the_hold(world):
    world.run = {"data": {"id": "R", "defaultDatasetId": "D", "status": "SUCCEEDED",
                          "chargedEventCounts": {"apify-actor-start": -3}}}
    world.page(BASE)
    r = world.run_check()[0]
    assert r["verdict"] == "FIRST COPY" and r["cost"]["total"] == 0.002


def test_cost_values_huge_int_is_not_a_cost():
    assert fetching.valid_cost(10 ** 400) is None


def test_cost_values_negative_zero_is_stored_as_zero():
    v = fetching.valid_cost(-0.0)
    assert v == 0.0 and math.copysign(1, v) == 1.0


def test_cost_values_huge_scorer_cost_keeps_the_verdict_and_the_hold(world, monkeypatch):
    from pagelog.watch import scoring
    monkeypatch.setattr(scoring, "score", REAL_SCORE)
    _reply(monkeypatch, "1" + "0" * 400, world)
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("Five judges", "Six judges"))
    r = world.run_check()[0]
    assert r["verdict"] == "REVIEW" and "check failed" not in r["rule"]
    assert r["score"]["cost"] == 0.001 and round(r["cost"]["total"], 8) == 0.00105
    settles = [e["actual_usd"] for e in world.ledger() if e["event"] == "settle"]
    assert settles[-1] == 0.001


def test_cost_values_huge_apify_count_keeps_the_hold_and_the_receipt_matches(world):
    world.run = {"data": {"id": "R", "defaultDatasetId": "D", "status": "SUCCEEDED",
                          "chargedEventCounts": {"apify-actor-start": 10 ** 400}}}
    world.page(BASE)
    r = world.run_check()[0]
    assert r["verdict"] == "FIRST COPY" and r["cost"]["total"] == 0.002
    assert next(e for e in world.ledger() if e["event"] == "settle")["actual_usd"] == 0.002


def test_cost_values_no_note_when_no_scorer_call_ran(world, monkeypatch):
    from pagelog.watch import scoring
    monkeypatch.setattr(scoring, "score", REAL_SCORE)
    world.page(BASE)
    world.run_check()
    from pagelog.core import ledger
    from pagelog.core.interfaces import BudgetExhausted
    real = ledger.reserve

    def reserve(amount, what):                    # only the scorer hold is refused
        if what == "scorer call":
            raise BudgetExhausted("2026-11-28")
        return real(amount, what)
    monkeypatch.setattr(ledger, "reserve", reserve)
    world.page(BASE.replace("Five judges", "Six judges"))
    r = world.run_check()[0]
    assert r["score"]["value"] is None and "cost_note" not in r["score"]
