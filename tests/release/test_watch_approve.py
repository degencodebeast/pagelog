"""Ticket 13g: `pagelog watch approve` and `pagelog watch accept-repo`."""
import json

import pytest

from pagelog import cli
from pagelog.core import clock, home, ledger, store
from pagelog.release import approve, flow, rules
import importlib

recheck = importlib.import_module("pagelog.verify.recheck")

A = {"url": "git+https://github.com/real/pkg.git"}
B = {"url": "git+https://github.com/attacker1/pkg.git"}


def _doc(*pairs):
    vs = {v: {"name": "pkg", "version": v, "repository": r} for v, r in pairs}
    return {"name": "pkg", "versions": vs, "dist-tags": {"latest": pairs[-1][0]}}


def _save(doc):
    store.save_copy("w", clock.stamp(), "npm", json.dumps(doc).encode())


def _state():
    return json.loads(flow._seen_path("w").read_text())


def _events(name):
    return [e for e in ledger.read(clock.lagos_day(clock.now())) if e.get("event") == name]


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch, world):
    return world


def test_approve_creates_a_minimal_state_then_judges_the_version():
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    got = approve.approve("w", "1.0.0")
    assert got["changed"] is True
    s = _state()
    assert s["judged"] == ["1.0.0"] and s["flagged"] == [] and s["versions"] == ["1.0.0", "1.0.1"]
    assert len(_events("watch_approve")) == 1 and _events("watch_approve")[0]["version"] == "1.0.0"
    assert recheck._state_shape_ok(s)
    assert rules._state(s)


def test_the_next_check_compares_against_the_approved_version():
    doc = _doc(("1.0.0", A), ("1.0.1", A), ("1.0.2", B))
    _save(doc)
    approve.approve("w", "1.0.0")
    out = rules.outcome(doc, ["1.0.0", "1.0.1", "1.0.2"], _state(), "w")
    assert out["stopped"] is None
    assert "repository_changed" in out["fired"]


def test_a_stuck_watch_names_the_approve_command():
    doc = _doc(("1.0.0", A), ("1.0.1", A))
    state = {"target": "1.0.0", "rules": [], "versions": ["1.0.0"], "flagged": [], "judged": []}
    out = rules.outcome(doc, [], state, "w")
    assert out["verdict"] == "UNKNOWN"
    assert "pagelog watch approve w <version>" in out["stopped"]


def test_approve_refuses_an_unknown_version_and_writes_nothing():
    _save(_doc(("1.0.0", A)))
    with pytest.raises(ValueError):
        approve.approve("w", "9.9.9")
    assert not flow._seen_path("w").exists() and _events("watch_approve") == []


def test_approve_refuses_a_flagged_version_and_writes_nothing():
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    s = {"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "flagged": ["1.0.1"], "judged": ["1.0.0"]}
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("w").write_text(json.dumps(s))
    with pytest.raises(ValueError):
        approve.approve("w", "1.0.1")
    assert _state() == s and _events("watch_approve") == []


def test_approve_twice_writes_one_ledger_line():
    _save(_doc(("1.0.0", A)))
    approve.approve("w", "1.0.0")
    assert approve.approve("w", "1.0.0")["changed"] is False
    assert len(_events("watch_approve")) == 1


def test_accept_repo_stores_the_normalized_value_and_logs():
    _save(_doc(("1.0.0", A), ("1.0.1", B)))
    approve.accept_repo("w", "https://github.com/Attacker1/pkg.git")
    s = _state()
    assert s["accepted_repository"] == "attacker1/pkg" and s["judged"] == []
    assert _events("watch_accept_repo")[0]["url"] == "https://github.com/Attacker1/pkg.git"
    assert recheck._state_shape_ok(s)


def test_accept_repo_refuses_another_repository():
    _save(_doc(("1.0.0", A), ("1.0.1", B)))
    with pytest.raises(ValueError):
        approve.accept_repo("w", "real/pkg")
    assert not flow._seen_path("w").exists() and _events("watch_accept_repo") == []


def test_repository_still_fires_before_the_accept_and_not_after():
    doc = _doc(("1.0.0", A), ("1.0.1", B), ("1.0.2", B))
    _save(doc)
    approve.approve("w", "1.0.0")
    tags = ["1.0.0", "1.0.1", "1.0.2"]
    before = [f["version"] for f in rules.check(doc, tags, _state(), "w") if f["rule"] == "repository_changed"]
    assert before == ["1.0.2"]   # the minimal state saw 1.0.1 already; the target still names the move
    approve.accept_repo("w", "attacker1/pkg")
    after = [f for f in rules.check(doc, tags, _state(), "w") if f["rule"] == "repository_changed"]
    assert after == []


def test_cli_commands(capsys):
    _save(_doc(("1.0.0", A)))
    assert cli.main(["watch", "approve", "w", "1.0.0"]) == 0
    assert cli.main(["watch", "approve", "w", "2.0.0"]) == 1
    assert "nothing written" in capsys.readouterr().err
    assert cli.main(["watch", "accept-repo", "w", "real/pkg"]) == 0
    assert _state()["accepted_repository"] == "real/pkg" and _state()["judged"] == ["1.0.0"]


def test_terminal_run_prints_the_ticket_scene(capsys):
    """The 'You see' line: a watch stuck at UNKNOWN, `watch approve`, the next check compares.
    Run with `pytest -s` to keep the printed run as evidence."""
    doc = _doc(("1.0.0", A), ("1.0.1", A))
    _save(doc)
    stuck = {"target": "1.0.0", "rules": [], "versions": ["1.0.0"], "flagged": [], "judged": []}
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("w").write_text(json.dumps(stuck))
    out = rules.outcome(doc, [], _state(), "w")
    with capsys.disabled():
        print(f"\n$ check (stuck): {out['verdict']} | {out['stopped']}")
        for argv in (["watch", "approve", "w", "9.9.9"], ["watch", "approve", "w", "1.0.0"],
                     ["watch", "accept-repo", "w", "other/repo"], ["watch", "accept-repo", "w", "real/pkg"]):
            print("$ pagelog " + " ".join(argv))
            print("exit", cli.main(argv))
        print("state:", json.dumps(_state()))
        o = rules.outcome(doc, ["1.0.0", "1.0.1"], _state(), "w")
        print(f"$ next check: {o['verdict']} (stopped: {o['stopped']})")
        for e in _events("watch_approve") + _events("watch_accept_repo"):
            print("ledger:", json.dumps(e, sort_keys=True))
    assert out["verdict"] == "UNKNOWN" and o["stopped"] is None


def test_the_live_unknown_names_the_approve_command_with_the_real_slug(world, monkeypatch):
    """`release.dispatch` (the production path) fills the real slug, never the literal "<watch>"."""
    from pagelog import release
    from pagelog.core.interfaces import WatchConfig
    w = WatchConfig(slug="my-pkg", kind="npm", npm_package="my-pkg")
    world.record = _doc(("1.0.0", A), ("1.0.1", A))
    flow._seen_path("my-pkg").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("my-pkg").write_text(json.dumps(
        {"target": "1.0.0", "rules": [], "versions": ["1.0.0"], "flagged": [], "judged": []}))
    r = release.dispatch(w)
    assert r["verdict"] == "UNKNOWN"
    assert "pagelog watch approve my-pkg <version>" in r["rule"] and "<watch>" not in r["rule"]
