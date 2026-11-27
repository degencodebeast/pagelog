"""The 17 labelled cases (ticket 21), offline: fake transport, fake scorer, in-memory Box."""
import json

import pytest

from conftest import FIX

CASES = json.loads((FIX / "cases.json").read_text())
FAILURES = json.loads((FIX / "failure_items.json").read_text())


def edited(case):
    base = (FIX / case.get("base", "page_base.md")).read_text()
    new = base
    for old, rep in case["edits"]:
        assert old in new, f"case {case['id']}: {old!r} not in the base"
        new = new.replace(old, rep, 1)
    return base, new


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['id']:02d}-{c['name']}")
def test_case(world, case):
    base, new = edited(case)
    world.page(base)
    first = world.run_check()[0]
    assert first["verdict"] == "FIRST COPY" and not world.alerts
    world.page(new)
    world.score_result = case.get("score")
    r = world.run_check()[0]
    assert r["verdict"] == case["expected"]
    assert bool(world.score_calls) is case["scored"]
    if "rule_has" in case:
        assert case["rule_has"] in r["rule"]
    assert r["injection_flags"] == case.get("flags", [])
    assert bool(world.alerts) is (case["expected"] == "ALERT")
    if r["alert"]:
        assert r["alert"]["prefix"] == r["hashes"]["file_sha256"]["value"][:16]
    assert r["cost"]["total"] > 0


@pytest.mark.parametrize("num", sorted(FAILURES))
def test_failed_fetch_is_unknown(world, num):
    case = FAILURES[num]
    world.page((FIX / "page_base.md").read_text())
    world.run_check()
    world.item = case["item"]
    r = world.run_check()[0]
    assert r["verdict"] == case["expected"] == "UNKNOWN" and r["kind"] == "unknown"
    assert not world.score_calls            # no score call
    assert r["hashes"] is None and r["copy_filename"] is None  # no copy
    assert "not a change" not in r["rule"].lower() and "wiped" not in r["rule"].lower()
    assert len(world.alerts) == 1 and world.alerts[0]["verdict"] == "UNKNOWN"
    assert r["cost"]["total"] > 0           # a failed check still costs
