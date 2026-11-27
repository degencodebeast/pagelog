import math

import pytest

from pagelog.core import cost, interfaces

CAP = 0.05


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), -1, -0.5,
                                 10 ** 400, True, False, "1", None])
def test_valid_cost_rejects(bad):
    assert cost.valid_cost(bad) is None
    assert interfaces.valid_cost(bad) is None


def test_valid_cost_accepts_and_turns_negative_zero_into_zero():
    assert cost.valid_cost(0.5) == 0.5 and cost.valid_cost(0) == 0.0
    v = cost.valid_cost(-0.0)
    assert v == 0.0 and math.copysign(1, v) == 1.0


def test_apify_run_cost_sums_list_prices():
    run = {"chargedEventCounts": {"apify-actor-start": 1, "fetch": 2}}
    assert cost.apify_run_cost(run, CAP) == 0.00305
    assert interfaces.apify_run_cost(run, CAP) == 0.00305
    assert cost.apify_run_cost({}, CAP) == 0.0


@pytest.mark.parametrize("counts", [{"apify-actor-start": float("nan")}, {"apify-actor-start": -1},
                                    {"apify-actor-start": True}, {"apify-actor-start": "1"},
                                    {"unknown-event": 1}])
def test_apify_run_cost_bad_input_is_none(counts):
    assert cost.apify_run_cost({"chargedEventCounts": counts}, CAP) is None


def test_cost_helpers_are_declared():
    assert {"valid_cost", "apify_run_cost"} <= set(interfaces.DECLARED)
