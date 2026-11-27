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
    from pagelog.core.interfaces import WatchConfig
    from pagelog.watch import watches
    for slug in ("w", "my-pkg", "pagelog-test-package"):
        watches.add(WatchConfig(slug=slug, kind="npm", npm_package=slug))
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


# ---------- review fixes: Q-13g-7 to Q-13g-11 ----------

def _scripted():
    """A manifest with an install script: the install-script rule flags it, nothing else does."""
    return {"scripts": {"postinstall": "node x.js"}}


def _doc_with(spec, extra=None):
    doc = _doc(*spec)
    for v, add in (extra or {}).items():
        doc["versions"][v].update(add)
    return doc


def test_approve_refuses_a_version_the_rules_flag_on_a_watch_with_no_state():
    _save(_doc_with([("1.0.0", A), ("1.0.1", A)], {"1.0.1": _scripted()}))
    with pytest.raises(ValueError, match="flagged"):
        approve.approve("w", "1.0.1")
    assert not flow._seen_path("w").exists() and _events("watch_approve") == []
    approve.approve("w", "1.0.0")   # the clean version is fine, and the state keeps 1.0.1 flagged
    assert _state()["flagged"] == ["1.0.1"] and _state()["judged"] == ["1.0.0"]


def test_approve_refuses_the_bad_version_of_the_latest_package_receipt():
    from pagelog.core import receipt
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    r = receipt.new("package", "w", verdict="ALERT", rule="x", package={"bad": "1.0.0"})
    store.cache_dir("w").mkdir(parents=True, exist_ok=True)
    (store.cache_dir("w") / f"{r['stamp']}.json").write_text(json.dumps(r))
    with pytest.raises(ValueError, match="flagged"):
        approve.approve("w", "1.0.0")


def test_approve_refuses_a_flagged_version_in_a_state_the_rules_cannot_read():
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    legacy = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "flagged": ["1.0.1"]}   # no `judged`
    flow._seen_path("w").write_text(json.dumps(legacy))
    with pytest.raises(ValueError, match="flagged"):
        approve.approve("w", "1.0.1")
    assert _state() == legacy
    approve.approve("w", "1.0.0")   # writing another version keeps the raw flagged list
    assert _state()["flagged"] == ["1.0.1"]


@pytest.mark.parametrize("name", ["w!", "W.", "../w", "w/../w", "other"])
def test_a_watch_name_that_is_not_a_plain_configured_slug_is_refused_with_no_file(name):
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    for fn, arg in ((approve.approve, "1.0.0"), (approve.accept_repo, "real/pkg")):
        with pytest.raises(ValueError, match="not a watch"):
            fn(name, arg)
    assert not any(home().rglob("*w!*")) and not (home() / "release").exists()
    assert _events("watch_approve") == [] and _events("watch_accept_repo") == []


def test_a_version_above_the_last_checked_target_is_refused_naming_the_highest():
    _save(_doc(("1.0.0", A), ("1.0.1", A), ("1.0.2", A)))
    s = {"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "flagged": [], "judged": ["1.0.0"]}
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("w").write_text(json.dumps(s))
    with pytest.raises(ValueError, match="highest you can approve is 1.0.1"):
        approve.approve("w", "1.0.2")
    assert _state() == s
    approve.approve("w", "1.0.1")


def test_a_check_write_between_approve_read_and_write_is_kept(monkeypatch):
    import threading
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("w").write_text(json.dumps(
        {"target": "1.0.0", "rules": [], "versions": ["1.0.0"], "flagged": [], "judged": ["1.0.0"]}))
    real, ran = approve._write, []

    def with_a_check(watch, state):
        t = threading.Thread(target=lambda: flow._mark_seen("w", "1.0.1", [], ["1.0.0", "1.0.1"], [], ["1.0.1"]))
        t.start()
        t.join(0.3)   # with the lock, the check waits here; without it, it is already done
        ran.append(t)
        real(watch, state)
    monkeypatch.setattr(approve, "_write", with_a_check)
    approve.accept_repo("w", "real/pkg")
    ran[0].join(5)
    assert _state()["target"] == "1.0.1"   # the check's write is the last word, never overwritten


def test_two_writers_never_raise_file_not_found():
    import threading
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    errors = []

    def check():
        try:
            for _ in range(150):
                flow._mark_seen("w", "1.0.1", [], ["1.0.0", "1.0.1"], [], ["1.0.0"])
        except Exception as e:   # noqa: BLE001
            errors.append(e)

    def approver():
        try:
            for _ in range(150):
                approve.accept_repo("w", "real/pkg")
        except Exception as e:   # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=f) for f in (check, check, approver, approver)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert errors == []
    assert json.loads(flow._seen_path("w").read_text())["target"] == "1.0.1"


def test_accept_repo_on_a_watch_with_no_state_does_not_silence_an_install_script_alert(world, monkeypatch):
    """The same number of alerts with and without the accept (H2)."""
    from pagelog import release
    from pagelog.core.interfaces import WatchConfig
    from release_world import TESTPKG, text
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    base = json.loads(TESTPKG.read_text())["versions"]["1.0.0"]
    rec = {"name": "pagelog-test-package", "dist-tags": {"latest": "1.0.1"}, "versions": {
        "1.0.0": {**base, "version": "1.0.0", "repository": A},
        "1.0.1": {**base, "version": "1.0.1", "repository": A, "scripts": {"postinstall": "node x.js"}}}}
    world.record = rec
    world.tags = ["v1.0.0", "v1.0.1"]

    def tells():
        return len(world.alerts) + len(world.cards)

    world.script = [text("1.0.1 adds an install script.", 1)]
    release.dispatch(w)
    without = tells()
    flow._seen_path(w.slug).unlink(missing_ok=True)   # the first run wrote its copy; no state
    approve.accept_repo(w.slug, "real/pkg")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")   # a new stamp: the copy is not saved twice
    world.script = [text("1.0.1 adds an install script.", 1)]
    before = tells()
    release.dispatch(w)
    assert without >= 1 and tells() - before == without


# ---------- Q-13g-13 ----------

def test_approve_refuses_a_version_only_a_soft_rule_flags():
    """1.0.1 drops the repository field: repository_dropped is soft (a review, never an alert)."""
    _save(_doc(("1.0.0", A), ("1.0.1", None)))
    with pytest.raises(ValueError, match="flagged"):
        approve.approve("w", "1.0.1")
    assert not flow._seen_path("w").exists() and _events("watch_approve") == []
    approve.approve("w", "1.0.0")
    assert _state()["flagged"] == []   # soft-only versions stay out of `flagged`: they stay quiet


def _two_version_state(**extra):
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    flow._seen_path("w").parent.mkdir(parents=True, exist_ok=True)
    flow._seen_path("w").write_text(json.dumps({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"],
                                                "flagged": [], "judged": [], **extra}))


def test_a_check_that_read_before_an_approve_keeps_the_approved_version():
    _two_version_state()
    approve.approve("w", "1.0.0")   # between the check's read and its write
    flow._mark_seen("w", "1.0.1", [], ["1.0.0", "1.0.1"], [], ["1.0.1"])   # the check's own list
    assert _state()["judged"] == ["1.0.0", "1.0.1"]


def test_a_check_that_read_before_an_accept_repo_keeps_the_accepted_repository():
    _two_version_state()
    approve.accept_repo("w", "real/pkg")
    flow._mark_seen("w", "1.0.1", [], ["1.0.0", "1.0.1"], [], ["1.0.1"])           # read before: none
    assert _state()["accepted_repository"] == "real/pkg"
    flow._mark_seen("w", "1.0.1", [], ["1.0.0", "1.0.1"], [], ["1.0.1"], "old/one")  # an older value
    assert _state()["accepted_repository"] == "real/pkg"   # the stored value wins


def test_the_lock_is_not_held_while_the_rules_run(monkeypatch):
    """`_flagged` is slow on a long history: approve and accept-repo run it before the lock."""
    import fcntl
    _save(_doc(("1.0.0", A), ("1.0.1", A)))
    held, real = [], approve._flagged

    def spy(watch, doc):
        with open(home() / "ledger.lock", "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        return real(watch, doc)
    monkeypatch.setattr(approve, "_flagged", spy)
    approve.approve("w", "1.0.0")
    approve.accept_repo("w", "real/pkg")
    assert held == [False, False]


def test_a_version_judged_earlier_and_flagged_by_this_check_leaves_judged():
    """Q-13g-14 D1: the tag of 1.0.0 was deleted, so this check flags it; a flag wins over the
    earlier approve, and over the stored list."""
    _two_version_state()
    approve.approve("w", "1.0.0")
    assert _state()["judged"] == ["1.0.0"]
    flow._mark_seen("w", "1.0.1", ["no_matching_tag"], ["1.0.0", "1.0.1"], ["1.0.0"], ["1.0.0", "1.0.1"])
    got = _state()
    assert got["judged"] == ["1.0.1"] and got["flagged"] == ["1.0.0"]
