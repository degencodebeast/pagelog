import json
import os
import tempfile
import threading
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

from pagelog.core import ledger
from pagelog.core.interfaces import BudgetExhausted

DAY = "2026-11-27"


def test_hypothesis_imports():
    import hypothesis

    assert hypothesis.__version__


@settings(max_examples=500, derandomize=True, deadline=None)
@given(amounts=st.lists(st.floats(min_value=0, max_value=0.12), min_size=1, max_size=6))
def test_concurrent_reserves_never_pass_day_cap_and_refusals_write_nothing(amounts):
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
        os.environ, {"PAGELOG_HOME": tmp, "PAGELOG_NOW": f"{DAY}T12:00:00Z"}
    ):
        barrier = threading.Barrier(len(amounts))
        granted, refused, errors = [], [], []

        def call(amount):
            barrier.wait()
            try:
                granted.append(ledger.reserve(amount, "prop"))
            except BudgetExhausted:
                refused.append(amount)
            except Exception as e:  # any other failure is a defect, not a refusal
                errors.append(e)

        threads = [threading.Thread(target=call, args=(a,)) for a in amounts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert len(granted) + len(refused) == len(amounts)
        assert sum(r.amount_usd for r in granted) <= ledger.DAY_CAP_USD + 1e-9
        path = Path(tmp) / "ledger.jsonl"
        lines = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        assert sorted(e["reservation"] for e in lines) == sorted(r.id for r in granted)
        assert all(e["event"] == "reserve" for e in lines)
