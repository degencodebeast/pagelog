"""A run cost above the run's own cap is not reported; counts in logs and receipts stay strict JSON."""
import json

import pytest

from pagelog import check
from pagelog.core import cost, interfaces
from pagelog.watch import fetching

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


GOOD_ITEM = {"fetch": {"httpStatusCode": 200, "loadedUrl": "https://x/"}, "markdown": "x" * 500}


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


@pytest.mark.parametrize("counts", [[1], [], "fetch", 7])
def test_cost_cap_counts_that_are_not_a_dict_are_not_reported(counts):
    assert cost.apify_run_cost({"chargedEventCounts": counts}, CAP) is None
    assert check.strict_counts({"chargedEventCounts": counts}) is None


def test_cost_cap_each_caller_passes_its_own_cap():
    assert check.apify_cost({"chargedEventCounts": {"fetch": 3}}) is None      # 0.0045 > 0.004
    assert check.apify_cost({"chargedEventCounts": {"fetch": 2}}) == 0.003
    assert fetching.run_cost({"chargedEventCounts": {"fetch": 34}}) is None    # 0.051 > 0.05
    assert fetching.run_cost({"chargedEventCounts": {"fetch": 33}}) == 0.0495


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_cost_cap_bad_usage_total_is_null_in_the_log_and_the_receipt(bad, monkeypatch, tmp_path):
    run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D", "usageTotalUsd": bad,
           "chargedEventCounts": {"fetch": 1}}
    logs = []
    check.check_once("s", "https://x/", None, check.Budget(0.0), IO(run),
                     lambda step, **f: logs.append((step, f)))
    assert next(f for step, f in logs if step == "fetch")["usage_total_usd"] is None
    for step, fields in logs:
        json.dumps(fields, allow_nan=False)

    ledger, receipts = tmp_path / "ledger.jsonl", []
    ledger.write_text("{}\n")
    monkeypatch.setattr(check, "LEDGER", str(ledger))
    monkeypatch.setattr(check, "save", lambda box, stamp, data, receipt: receipts.append(receipt))
    io = check.GatewayIO.__new__(check.GatewayIO)
    io.box = None
    io.save("s", "https://x/", run, GOOD_ITEM, "x" * 500, 200)
    assert receipts[0]["apify_usage_total_usd"] is None
    json.dumps(receipts[0], allow_nan=False)


class ScoringIO(IO):
    def __init__(self, run, cost):
        super().__init__(run)
        self.cost = cost

    def save(self, *a):
        r = super().save(*a)
        r["hashes"]["body_sha256"] = {"value": "new"}
        return r

    def score(self, url, removed, added):
        return {"score": 0, "reason": "r", "model": "m", "cost_usd": self.cost}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, True, "1"])
def test_cost_cap_bad_scorer_cost_settles_at_the_scorer_hold(bad):
    import hashlib
    run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D", "chargedEventCounts": {"fetch": 1}}
    prev = {"box_path": "p", "box_file_id": "1", "body": "old",
            "body_sha256": hashlib.sha256(b"old").hexdigest()}
    budget, logs = check.Budget(0.0), []
    check.check_once("s", "https://x/", prev, budget, ScoringIO(run, bad),
                     lambda step, **f: logs.append((step, f)))
    total = next(f["check_cost_usd"] for step, f in logs if step == "verdict")
    assert next(f for step, f in logs if step == "score")["cost_usd"] is None
    assert total == budget.spent == round(0.0015 + check.SCORER_RESERVE_USD, 8)
    for step, fields in logs:
        json.dumps(fields, allow_nan=False)


def test_cost_cap_good_scorer_cost_is_kept():
    import hashlib
    run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D", "chargedEventCounts": {"fetch": 1}}
    prev = {"box_path": "p", "box_file_id": "1", "body": "old",
            "body_sha256": hashlib.sha256(b"old").hexdigest()}
    budget = check.Budget(0.0)
    check.check_once("s", "https://x/", prev, budget, ScoringIO(run, 0.0002), lambda *a, **k: None)
    assert budget.spent == round(0.0015 + 0.0002, 8)
