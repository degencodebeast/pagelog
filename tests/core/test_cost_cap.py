"""A run cost above the run's own cap is not reported; counts in logs and receipts stay strict JSON."""
import json

import pytest

from pagelog import check
from pagelog.core import cost, interfaces

CAP = 0.004


@pytest.mark.parametrize("count", [10 ** 300, 1e300])
def test_cost_cap_huge_finite_count_is_not_a_cost(count):
    run = {"chargedEventCounts": {"fetch": count}}
    assert cost.apify_run_cost(run, CAP) is None
    assert interfaces.apify_run_cost(run, CAP) is None


def test_cost_cap_cost_exactly_at_the_cap_is_kept():
    run = {"chargedEventCounts": {"fetch": 2}}  # 2 * 0.0015 = 0.003
    assert cost.apify_run_cost(run, 0.003) == 0.003
    assert cost.apify_run_cost(run, 0.0029999) is None


def test_cost_cap_normal_cost_is_exact():
    assert cost.apify_run_cost({"chargedEventCounts": {"actor-start": 1, "fetch": 1}}, CAP) == 0.00155


class IO:
    def __init__(self, run):
        self.run = run

    def fetch(self, url):
        return self.run

    def items(self, run):
        return [{"fetch": {"httpStatusCode": 200, "loadedUrl": "https://x/"}, "markdown": "x" * 500}]

    def save(self, *a):
        return {"box_path": "p", "box_file_id": "1", "version": 2, "file_bytes": 1,
                "hashes": {"box_sha1": {"value": "s", "matches_local": True},
                           "body_sha256": {"value": "b"}, "file_sha256": {"value": "f"}}}


@pytest.mark.parametrize("count", [float("nan"), float("inf"), -1, True, 10 ** 300, None])
def test_cost_cap_skeleton_settles_at_the_hold_and_logs_strict_json(count):
    run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D",
           "chargedEventCounts": {"actor-start": count, "fetch": 1}}
    budget, logs = check.Budget(0.0), []
    check.check_once("s", "https://x/", None, budget, IO(run), lambda step, **f: logs.append((step, f)))
    assert budget.spent == check.APIFY_CAP_USD
    for step, fields in logs:
        json.dumps(fields, allow_nan=False)
    fetch = next(f for step, f in logs if step == "fetch")
    assert fetch["charged_events"] == {"actor-start": (count if count == 10 ** 300 else None), "fetch": 1}


def test_cost_cap_strict_counts_keep_only_non_negative_ints():
    run = {"chargedEventCounts": {"a": 3, "b": float("nan"), "c": -1, "d": True, "e": "1"}}
    assert check.strict_counts(run) == {"a": 3, "b": None, "c": None, "d": None, "e": None}
    assert check.strict_counts({}) is None


@pytest.mark.parametrize("count", [1.5, 2.0, True, False])
def test_cost_cap_non_integer_count_is_not_reported(count):
    assert cost.valid_count(count) is None
    assert cost.apify_run_cost({"chargedEventCounts": {"fetch": count}}, CAP) is None
    assert check.strict_counts({"chargedEventCounts": {"fetch": count}}) == {"fetch": None}


def test_cost_cap_int_count_prices_normally():
    assert cost.valid_count(3) == 3 and interfaces.valid_count(0) == 0
    assert cost.apify_run_cost({"chargedEventCounts": {"fetch": 2}}, CAP) == 0.003
