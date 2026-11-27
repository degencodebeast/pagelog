"""The walking skeleton prices a run through the shared helpers; a bad cost settles at the hold."""
import pytest

from pagelog import check
from pagelog.core import interfaces

GOOD_ITEM = {"fetch": {"httpStatusCode": 200, "loadedUrl": "https://x/"}, "markdown": "x" * 500}


class IO:
    def __init__(self, run):
        self.run = run

    def fetch(self, url):
        return self.run

    def items(self, run):
        return [GOOD_ITEM]

    def save(self, *a):
        return {"box_path": "p", "box_file_id": "1", "version": 2, "file_bytes": 1,
                "hashes": {"box_sha1": {"value": "s", "matches_local": True},
                           "body_sha256": {"value": "b"}, "file_sha256": {"value": "f"}}}


def run_check(counts):
    run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D", "chargedEventCounts": counts}
    budget, logs = check.Budget(0.0), []
    verdict, _ = check.check_once("s", "https://x/", None, budget, IO(run),
                                  lambda step, **f: logs.append((step, f)))
    total = next(f["check_cost_usd"] for step, f in logs if step == "verdict")
    return run, budget, verdict, total


def test_check_cost_one_price_table():
    assert not hasattr(check, "APIFY_PRICE")


def test_check_cost_normal_run_equals_the_shared_helper():
    run, budget, verdict, total = run_check({"actor-start": 1, "fetch": 1})
    assert verdict == "FIRST COPY"
    assert total == budget.spent == interfaces.apify_run_cost(run, check.APIFY_CAP_USD) == 0.00155


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, "1", 10 ** 400, None])
def test_check_cost_bad_count_settles_at_the_hold(bad):
    run, budget, _, total = run_check({"actor-start": bad})
    assert interfaces.apify_run_cost(run, check.APIFY_CAP_USD) is None
    assert total == budget.spent == check.APIFY_CAP_USD


def test_check_cost_unknown_event_settles_at_the_hold():
    run, budget, _, total = run_check({"nope": 1})
    assert interfaces.apify_run_cost(run, check.APIFY_CAP_USD) is None
    assert total == budget.spent == check.APIFY_CAP_USD
