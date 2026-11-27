"""Print the labelled axios replay run on fixtures (ticket Verify live, evidence 13a-replay.txt).

    env -u VIRTUAL_ENV UV_OFFLINE=1 uv run python tests/release/run_replay.py

Fully offline: the fake transport plays Apify, GitHub, OSV and the model (scripted replies);
the rules, agent loop, budget hook, pin diff check, receipt and PR plan are the shipped code.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from release_world import REPLAY, World, axios_script  # noqa: E402
from pagelog import release  # noqa: E402
from pagelog.core import cards  # noqa: E402
from pagelog.core.interfaces import WatchConfig  # noqa: E402
from pagelog.release import rules  # noqa: E402


class _Patch:
    def __init__(self):
        self.undo = []

    def setattr(self, obj, name, value):
        self.undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def setenv(self, k, v):
        import os
        os.environ[k] = v


def report(r: dict, world: World) -> str:
    p = r["package"]
    by_rule = {f["rule"]: f for f in rules.suspect(REPLAY.read_bytes(), r["tags"] or [])}
    out = ["Replay of a saved record (GHSA-fw8c-xr5c-95f9; fake transport, no live call)",
           f"Receipt {r['id']}  kind {r['kind']}  verdict {r['verdict']}  replay {r['replay']}",
           f"Record {r['copy_filename']}  sha256 {r['hashes']['file_sha256']['value']}", "",
           f"Suspect rules on {p['name']} {p['bad']} (previous {by_rule and next(iter(by_rule.values()))['previous']}):"]
    for name in rules.RULES:
        f = by_rule.get(name)
        out.append(f"  {name}: " + (f"FIRED  {'; '.join(f['evidence'])}" if f else "not fired"))
    out += [f"  {e}" for e in p["evidence"] if e.startswith(("note", "evidence"))]
    out += ["", "Agent tool calls (hook log; cross-checked with RunOutput.tools):"]
    for i, c in enumerate(r["tool_calls"], 1):
        if c["tool"] == "cross_check":
            out.append(f"  cross-check: {c['result']}")
        else:
            out.append(f"  {i}. {c['tool']}({c['args']}) allowed={c['allowed']} -> {c['result'][:160]}")
    out += [f"  refused calls: {len(r['refusals'])}", f"  agent found: {world.cards[0]['found']}", "",
            "Cost:"] + [f"  {i['what']}: USD {i['usd']}" for i in r["cost"]["items"]] + \
           [f"  total: USD {r['cost']['total']} (agent cap USD 0.01)", ""]
    plan = cards.get(p["card_id"]).plan
    out += ["PR plan (on the fix card, not opened):", f"  title: {plan['title']}",
            f"  branch: {plan['branch']}", f"  repo exposure: {p['exposure']}",
            "  diff (pin only, passed the TC2 diff check):"] + [f"    {x}" for x in plan["diff"]]
    out += ["", f"Fix card: card {p['card_id']}, message_id {r['alert']['message_id']}, "
                f"date {r['alert']['date']}, prefix {r['alert']['prefix']} (written into the receipt "
                f"after alert_fix_card returned)"]
    return "\n".join(out)


def main() -> int:
    patch = _Patch()
    with tempfile.TemporaryDirectory() as home:
        world = World(patch, Path(home))
        world.script = axios_script()
        r = release.dispatch(WatchConfig(slug="axios", kind="npm", npm_package="axios"),
                             replay=str(REPLAY))
        print(report(r, world))
        for obj, name, old in reversed(patch.undo):
            setattr(obj, name, old)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
