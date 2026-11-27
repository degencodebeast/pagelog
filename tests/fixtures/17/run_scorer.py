"""Sitting 2 runner: the 4 scorer cases, 3 runs each, through the real `watch.scoring.score`.

    python tests/fixtures/17/run_scorer.py --dry-run     # print the plan, no call
    python tests/fixtures/17/run_scorer.py --self-test   # fake scorer, offline
    python tests/fixtures/17/run_scorer.py --live        # 12 paid calls (builder's yes needed)

It never retries, stops at the first error or refusal, and stops before a call that could
pass the cost ceiling. It never changes the scorer prompt, threshold or rules (TC41b).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
FIX07 = HERE.parent / "07"
RUNS = HERE / "runs"
CASE_IDS = (5, 7, 12, 13)  # the cases the scorer decides (issue 21, T2)
RUNS_PER_CASE = 3
CEILING_USD = 0.01
_WATCH = SimpleNamespace(section_start="", section_end="")  # no section markers


def load_changes() -> list[dict[str, Any]]:
    from pagelog.watch import text
    cases = {c["id"]: c for c in json.loads((FIX07 / "cases.json").read_text())}
    out = []
    for cid in CASE_IDS:
        c = cases[cid]
        assert c["scored"], cid
        base = (FIX07 / c.get("base", "page_base.md")).read_text()
        new = base
        for old, rep in c["edits"]:
            assert old in new, f"case {cid}: {old!r} not in the base"
            new = new.replace(old, rep, 1)
        diff = text.diff(text.clean(base, _WATCH), text.clean(new, _WATCH))
        out.append({"case": cid, "name": c["name"], "change": {"url": "https://example.test/p", **diff}})
    return out


def _record(case: dict[str, Any], run: int, sc: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    usage = sc.get("usage") or {}
    return {"case": case["case"], "name": case["name"], "run": run, "score": sc["score"],
            "reason": sc["reason"], "requested_model": sc["requested_model"], "model": sc["model"],
            "provider": sc["provider"], "cost_reported": usage.get("cost"),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"), "cost_usd": sc["cost_usd"],
            "verdict": verdict["verdict"], "rule": verdict["rule"],
            "error": sc["error"], "refused": sc["refusal"] is not None,
            "time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def run_all(score_fn: Callable[[dict[str, Any]], dict[str, Any]], out_dir: Path,
            hold_usd: float, ceiling: float = CEILING_USD) -> tuple[list[dict[str, Any]], str]:
    """Returns (records written, stop reason). The reason is "done" after all 12 runs."""
    from pagelog.core import rules
    from pagelog.watch.job import verdict
    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    total = 0.0
    worst = hold_usd  # estimate for the next call: the highest real cost seen, at least the hold
    for case in load_changes():
        for run in range(1, RUNS_PER_CASE + 1):
            path = out_dir / f"case{case['case']:02d}_run{run}.json"
            claim = path.with_name(path.name + ".pending")
            for f in (path, claim):
                if f.exists():
                    return records, f"stop: {f.name} exists (no repeat paid run; check it by hand)"
            if total + worst > ceiling + 1e-9:
                return records, f"stop: next call could pass the ceiling (spent {total:.6f})"
            try:
                claim.open("x").close()  # a crash after the paid call leaves this file
            except FileExistsError:
                return records, f"stop: {claim.name} exists (another run is paying)"
            sc = score_fn(case["change"])  # one call, never retried
            cost = sc["cost_usd"]
            if isinstance(cost, (int, float)) and math.isfinite(cost) and cost >= 0:
                total += cost
                worst = max(worst, cost)
            else:
                total += worst
            rec = _record(case, run, sc, verdict(case["change"], sc, rules.VERSION))
            path.write_text(json.dumps(rec, indent=2) + "\n")
            records.append(rec)
            claim.unlink()
            if sc["score"] is None or sc["error"] or sc["refusal"]:
                return records, f"stop: case {case['case']} run {run}: {sc['error'] or 'no score'}"
    return records, "done"


def dry_run() -> None:
    from pagelog.watch import scoring
    print(f"model: {scoring.MODEL} (reasoning low, max_tokens 300, strict JSON)")
    print(f"planned calls: {len(CASE_IDS) * RUNS_PER_CASE} ({len(CASE_IDS)} cases x {RUNS_PER_CASE} runs)")
    for c in load_changes():
        print(f"  case {c['case']:>2} {c['name']}: removed {c['change']['removed']} added {c['change']['added']}")
    print(f"ledger hold per call: USD {scoring.HOLD_USD}; run ceiling: USD {CEILING_USD}")
    worst = int(CEILING_USD / scoring.HOLD_USD + 1e-9)
    print(f"worst case (no cost reported): stops after {worst} calls; with real costs all 12 run")
    print("no call was made")


def self_test() -> None:
    from pagelog.watch import scoring
    base = {"requested_model": scoring.MODEL, "model": "m", "provider": "p",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0001},
            "cost_usd": 0.0001, "error": None, "refusal": None}

    def ok(change):
        return {**base, "score": 1, "reason": "fake"}
    keys = {"case", "name", "run", "score", "reason", "requested_model", "model", "provider",
            "cost_reported", "prompt_tokens", "completion_tokens", "cost_usd", "verdict", "rule", "error",
            "refused", "time_utc"}
    with tempfile.TemporaryDirectory() as d:
        recs, why = run_all(ok, Path(d), scoring.HOLD_USD)
        assert why == "done" and len(recs) == 12, (why, len(recs))
        assert all(set(r) == keys for r in recs)
        assert len(list(Path(d).glob("*.json"))) == 12
        assert recs[0]["case"] == 5 and recs[-1]["case"] == 13
        _, why = run_all(ok, Path(d), scoring.HOLD_USD)
        assert why.startswith("stop: case05_run1.json exists"), why
    with tempfile.TemporaryDirectory() as d:  # first error stops, no retry
        calls = []

        def bad(change):
            calls.append(1)
            return {**base, "score": None, "reason": None, "error": "boom"}
        recs, why = run_all(bad, Path(d), scoring.HOLD_USD)
        assert len(calls) == 1 and len(recs) == 1 and "boom" in why, (calls, why)
    with tempfile.TemporaryDirectory() as d:  # a refusal stops
        def refused(change):
            return {**base, "score": None, "reason": None, "error": "refused at x", "refusal": object()}
        recs, why = run_all(refused, Path(d), scoring.HOLD_USD)
        assert len(recs) == 1 and recs[0]["refused"] is True
    with tempfile.TemporaryDirectory() as d:  # the ceiling stops before a call
        def dear(change):
            return {**base, "score": 1, "reason": "x", "cost_usd": 0.004}
        recs, why = run_all(dear, Path(d), scoring.HOLD_USD)
        assert len(recs) == 2 and "ceiling" in why, (len(recs), why)
        assert sum(r["cost_usd"] for r in recs) <= CEILING_USD
        assert recs[0]["cost_reported"] == 0.0001 and not list(Path(d).glob("*.pending"))
    with tempfile.TemporaryDirectory() as d:  # no cost reported: assumed hold, visible as null
        def nocost(change):
            return {**base, "score": 1, "reason": "x", "usage": None, "cost_usd": scoring.HOLD_USD}
        recs, why = run_all(nocost, Path(d), scoring.HOLD_USD)
        assert len(recs) == 10 and recs[0]["cost_reported"] is None
        assert sum(r["cost_usd"] for r in recs) <= CEILING_USD
    with tempfile.TemporaryDirectory() as d:  # a crash after the paid call leaves a claim
        def crash(change):
            raise RuntimeError("settle failed")
        try:
            run_all(crash, Path(d), scoring.HOLD_USD)
            raise AssertionError("crash must propagate")
        except RuntimeError:
            pass
        assert [p.name for p in Path(d).glob("*.pending")] == ["case05_run1.json.pending"]
        calls = []

        def count(change):
            calls.append(1)
            return ok(change)
        recs, why = run_all(count, Path(d), scoring.HOLD_USD)
        assert not calls and "pending" in why, (calls, why)
    with tempfile.TemporaryDirectory() as d:  # two runners at once do not pay twice
        calls = []
        lock = threading.Lock()

        def slow(change):
            with lock:
                calls.append(1)
            return {**ok(change), "cost_usd": 0.0007}
        ts = [threading.Thread(target=run_all, args=(slow, Path(d), scoring.HOLD_USD)) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        recs = [json.loads(p.read_text()) for p in Path(d).glob("*.json")]
        assert len(calls) <= 12 and len(recs) == len(calls)
        assert sum(r["cost_usd"] for r in recs) <= CEILING_USD
    print("self-test: ok (record shape, 12 runs, no repeat, stop on error, refusal and ceiling, claim after crash, two runners)")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.dry_run:
        dry_run()
    elif a.self_test:
        self_test()
    elif a.live:
        from pagelog.watch import scoring
        recs, why = run_all(scoring.score, RUNS, scoring.HOLD_USD)
        print(f"{len(recs)} runs written to {RUNS}; total cost USD {sum(r['cost_usd'] or 0 for r in recs):.6f}; {why}")
        return 0 if why == "done" else 1
    else:
        print("refused: pass --live (paid), --dry-run or --self-test", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
