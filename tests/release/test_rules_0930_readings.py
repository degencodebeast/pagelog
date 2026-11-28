"""Ticket 13d: the builder's 09:30 rule readings (TC66: Q-13a-4, Q-13a-7, Q-13a-3 B; Q-05h-2).

Records: the labelled axios replay (`axios_replay.json`, "Replay of a saved record") and the
labelled synthetic test package record. Edits to them are made in memory, per test.
"""
import json

import pytest

from release_world import DEMO, REPLAY, TESTPKG, axios_script, synthetic_lock
from pagelog import release
from pagelog.core import cards, config, interfaces
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, pin, rules, sources, urls

AXIOS_TAGS = ["v1.14.0", "v1.13.6", "v1.13.5", "v0.30.3"]
AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")


def axios():
    return rules.load(REPLAY.read_bytes())


def pkg():
    return rules.load(TESTPKG.read_bytes())


def rules_of(flags):
    return sorted({f["rule"] for f in flags})


@pytest.fixture
def demo(world):
    config.set_value("demo_repo", DEMO)
    return world


# ---------- (1) the version walk ----------

def test_walk_checks_every_version_since_the_last_check_against_the_last_version_seen():
    doc = axios()
    doc["versions"]["1.14.0"]["dependencies"]["left-pad"] = "1.3.0"   # in memory only
    last = {"target": "1.13.6", "versions": ["1.13.5", "1.13.6"], "judged": ["1.13.5", "1.13.6"], "flagged": []}
    flags = rules.check(doc, AXIOS_TAGS, last)
    assert sorted({(f["version"], f["previous"]) for f in flags}) == [
        ("1.14.0", "1.13.6"), ("1.14.1", "1.13.6")]
    dep = next(f for f in flags if f["version"] == "1.14.1" and f["rule"] == "new_dependency")
    assert dep["evidence"] == ["plain-crypto-js@^4.2.1 is new since 1.13.6"]


def test_walk_takes_prereleases_the_same_way():
    doc = axios()
    doc["versions"]["1.15.0-beta.1"] = {**doc["versions"]["1.14.0"], "version": "1.15.0-beta.1",
                                        "dependencies": {"left-pad": "1.3.0"}}
    last = {"target": "1.14.1", "versions": rules.releases(axios()), "judged": rules.releases(axios()), "flagged": ["1.14.1"]}
    flags = rules.check(doc, AXIOS_TAGS + ["v1.15.0-beta.1"], last)
    assert {(f["version"], f["previous"], f["rule"]) for f in flags} >= {
        ("1.15.0-beta.1", "1.14.0", "new_dependency")}   # base: last unflagged (Q-13d-3 b)


def test_walk_base_is_the_last_unflagged_version_so_a_repeated_dependency_fires():
    doc = pkg()   # 1.0.1 was flagged at the last check for its new dependency `ms`
    doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.1"], "version": "1.0.2"}
    last = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"], "flagged": ["1.0.1"]}
    assert rules.walk_base(doc, last) == "1.0.0"
    dep = [f for f in rules.check(doc, [], last) if f["rule"] == "new_dependency"]
    assert [(f["version"], f["previous"], f["evidence"]) for f in dep] == [
        ("1.0.2", "1.0.0", ["still carries ms first added in 1.0.1 (ms@2.1.3, not in 1.0.0)"])]


def _many(n):
    doc = pkg()
    for i in range(n):
        doc["versions"][f"1.1.{i}"] = {**doc["versions"]["1.0.0"], "version": f"1.1.{i}"}
    return doc


def test_walk_caps_at_twenty_versions():
    last = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"], "flagged": []}
    assert len({f["version"] for f in rules.check(_many(20), [], last)}) <= 20
    with pytest.raises(rules.TooManyReleases, match="too many releases: 21"):
        rules.check(_many(21), [], last)


def test_no_state_compares_the_target_with_the_release_below_it():
    assert rules.check(axios(), AXIOS_TAGS, None) == rules.flags_for(axios(), "1.14.1", AXIOS_TAGS)
    old_pointer = {"target": "1.14.1", "rules": ["new_dependency"]}   # before 13d: no versions
    assert rules.check(axios(), AXIOS_TAGS, old_pointer) == rules.check(axios(), AXIOS_TAGS, None)


def test_too_many_releases_gives_unknown_and_keeps_the_last_state(demo, monkeypatch):
    world = demo
    world.record = json.loads(json.dumps(_many(21)))
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    state = {"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"], "flagged": []}
    p = flow._seen_path(w.slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state))
    r = release.dispatch(w)
    assert r["verdict"] == "UNKNOWN" and r["rule"].startswith("too many releases: 21")
    assert world.alerts[-1]["id"] == r["id"] and not world.cards and not world.model_requests
    assert json.loads(p.read_text()) == state


# ---------- (2) peerDependencies ----------

def test_a_new_peer_dependency_fires_the_new_dependency_rule():
    doc = pkg()
    doc["versions"]["1.0.1"]["dependencies"] = {}
    doc["versions"]["1.0.1"]["peerDependencies"] = {"react": "^18.0.0"}
    f = [f for f in rules.flags_for(doc, "1.0.1", []) if f["rule"] == "new_dependency"]
    assert f[0]["evidence"] == ["react@^18.0.0 is new since 1.0.0"]


# ---------- (3) install scripts ----------

@pytest.mark.parametrize("key", ["gypfile", "hasInstallScript"])
def test_gypfile_or_has_install_script_counts_as_an_install_script(key):
    doc = pkg()
    doc["versions"]["1.0.1"]["scripts"] = {}
    doc["versions"]["1.0.1"][key] = True
    f = [f for f in rules.flags_for(doc, "1.0.1", []) if f["rule"] == "new_install_script"]
    assert f[0]["evidence"] == [f"{key} script is new since 1.0.0"]


def test_a_changed_install_script_text_fires():
    doc = pkg()
    doc["versions"]["1.0.0"]["scripts"] = {"postinstall": "node harmless.js"}
    f = [f for f in rules.flags_for(doc, "1.0.1", []) if f["rule"] == "new_install_script"]
    assert f[0]["evidence"] == ["postinstall script changed since 1.0.0"]
    doc["versions"]["1.0.0"]["scripts"] = dict(doc["versions"]["1.0.1"]["scripts"])
    assert "new_install_script" not in rules_of(rules.flags_for(doc, "1.0.1", []))


# ---------- (4) repository changed ----------

def test_a_changed_repository_fires_repository_changed():
    doc = pkg()
    doc["versions"]["1.0.1"]["repository"] = {"type": "git",
                                              "url": "git+https://github.com/attacker1/pkg.git"}
    f = [f for f in rules.flags_for(doc, "1.0.1", []) if f["rule"] == "repository_changed"]
    assert f[0]["evidence"] == ["repository attacker1/pkg differs from "
                                "example-owner/pagelog-test-package at 1.0.0"]
    same = pkg()
    same["versions"]["1.0.1"]["repository"] = "github:example-owner/pagelog-test-package"
    assert "repository_changed" not in rules_of(rules.flags_for(same, "1.0.1", []))


def test_a_dropped_repository_fires_repository_dropped_not_the_full_rule():
    """Q-13d-D, D1 split (13f): a dropped field fires `repository_dropped` (REVIEW only).
    The replay keeps 1.14.0's repository, so it fires neither repository rule."""
    assert not {"repository_changed", "repository_dropped"} & set(
        rules_of(rules.suspect(REPLAY.read_bytes(), AXIOS_TAGS)))
    doc = pkg()
    del doc["versions"]["1.0.1"]["repository"]
    got = rules_of(rules.flags_for(doc, "1.0.1", []))
    assert "repository_dropped" in got and "repository_changed" not in got


# ---------- (5) version removed ----------

def _gone(doc):
    del doc["versions"]["1.14.1"]
    doc["dist-tags"]["latest"] = "1.14.0"
    return doc


def test_a_version_seen_and_now_gone_is_flagged_and_says_if_it_was_flagged():
    last = {"target": "1.14.1", "versions": rules.releases(axios()), "judged": rules.releases(axios()), "flagged": ["1.14.1"]}
    flags = [f for f in rules.check(_gone(axios()), AXIOS_TAGS, last)
             if f["rule"] == "version_removed"]
    assert [(f["version"], f["evidence"]) for f in flags] == [
        ("1.14.1", ["1.14.1 was in the registry at the last check and is gone now (it was flagged)"])]
    last["flagged"] = []
    flags = [f for f in rules.check(_gone(axios()), AXIOS_TAGS, last)
             if f["rule"] == "version_removed"]
    assert flags[0]["evidence"] == ["1.14.1 was in the registry at the last check and is gone now"]


def test_axios_live_then_1_14_1_removed_gives_alert_version_removed(demo, monkeypatch):
    world = demo
    world.script = axios_script()
    first = release.dispatch(AXIOS)
    assert first["verdict"] == "ALERT" and first["package"]["good"] == "1.14.0"
    world.record = _gone(json.loads(REPLAY.read_text()))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "ALERT" and r["package"]["rules_fired"] == ["version_removed"]
    assert r["rule"] == "version removed: 1.14.1" and len(world.cards) == 1
    assert world.alerts[-1]["id"] == r["id"] and r["alert"]["message_id"] == 77
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T11:40:00Z")
    assert release.dispatch(AXIOS)["verdict"] != "ALERT"     # told once


def test_an_unflagged_version_removed_gives_review(demo, monkeypatch):
    world = demo
    doc = json.loads(REPLAY.read_text())
    w = WatchConfig(slug="axios", kind="npm", npm_package="axios")
    p = flow._seen_path(w.slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"target": "1.14.0", "rules": [], "flagged": [],
                             "versions": ["1.13.5", "1.13.6", "1.13.7", "1.14.0"], "judged": ["1.13.5", "1.13.6", "1.13.7", "1.14.0"]}))
    del doc["versions"]["1.14.1"]
    doc["dist-tags"]["latest"] = "1.14.0"
    world.record = doc
    r = release.dispatch(w)
    assert r["verdict"] == "REVIEW" and r["rule"] == "version removed: 1.13.7"
    assert not world.cards and not world.model_requests


def test_a_replay_never_reads_the_last_state(demo):
    world = demo
    p = flow._seen_path("axios")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"target": "1.14.1", "rules": [], "flagged": ["1.14.1"],
                             "versions": ["1.13.5", "1.13.6", "1.14.0", "1.14.1", "1.14.2"], "judged": ["1.13.5", "1.13.6", "1.14.0", "1.14.1", "1.14.2"]}))
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    assert "version_removed" not in r["package"]["rules_fired"] and r["verdict"] == "ALERT"


# ---------- (6) a pin target carries nothing a flagged release added ----------

def test_good_never_carries_a_dependency_a_flagged_release_added():
    doc = axios()
    for v in ("1.13.6", "1.14.0"):
        doc["versions"][v]["dependencies"]["plain-crypto-js"] = "4.2.1"
    flags = rules.flags_for(doc, "1.14.1", AXIOS_TAGS, "1.13.5")
    assert "new_dependency" in rules_of(flags)
    assert not rules.flags_for(doc, "1.14.0", AXIOS_TAGS)   # no flag of its own
    assert rules.good_version(doc, "1.14.1", AXIOS_TAGS, flags) == "1.13.5"


def test_good_never_carries_an_install_script_a_flagged_release_added():
    doc = axios()
    for v in ("1.13.6", "1.14.0", "1.14.1"):
        doc["versions"][v]["scripts"] = {"postinstall": "node setup.js"}
    flags = rules.flags_for(doc, "1.14.1", AXIOS_TAGS, "1.13.5")
    assert "new_install_script" in rules_of(flags)
    assert not rules.flags_for(doc, "1.14.0", AXIOS_TAGS)   # no flag of its own
    assert rules.good_version(doc, "1.14.1", AXIOS_TAGS, flags) == "1.13.5"


# ---------- (7) a failed open_pr ----------

def _approved_card(world):
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    cards.decide(r["package"]["card_id"], "approved")
    return r["package"]["card_id"]


def test_a_refused_open_pr_writes_pr_failed_and_never_retries(demo, monkeypatch):
    world = demo
    cid = _approved_card(world)
    world.refuse[r"/pulls$"] = "endpoint is not in allowed list"
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:46:00Z")
    a = release.open_pr(cid)
    assert a["kind"] == "approve" and a["verdict"] == "UNKNOWN"
    assert a["rule"].startswith("PR failed: refused at our_allow_list")
    world.refuse.clear()
    with pytest.raises(ValueError, match="no second try"):
        release.open_pr(cid)
    assert sum(1 for c in world.calls if c.endswith("/pulls")) == 1 and world.pulls == []


def test_an_odd_github_reply_writes_pr_failed(demo, monkeypatch):
    import httpx
    world = demo
    cid = _approved_card(world)
    orig = world.github

    def gh(req, path):
        if path.endswith("/pulls"):
            return httpx.Response(201, text="not json")
        return orig(req, path)
    world.github = gh
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:46:00Z")
    a = release.open_pr(cid)
    assert a["rule"].startswith("PR failed: ") and "no retry" in a["rule"]


# ---------- (8) pin.py reads demo_repo from config ----------

def test_demo_repo_comes_from_config_not_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_DEMO_REPO", "env-owner/env-repo")
    with pytest.raises(ValueError, match="demo_repo is not set"):
        pin.demo_repo()
    config.set_value("demo_repo", DEMO)
    assert pin.demo_repo() == DEMO


def test_a_hand_edited_demo_repo_is_checked_when_read(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    config.path().parent.mkdir(parents=True, exist_ok=True)
    config.path().write_text('demo_repo = "owner/../etc"\n')
    with pytest.raises(ValueError, match="not an owner/repo name"):
        pin.demo_repo()


# ---------- Q-05h-2: one owner/name rule ----------

def test_sources_and_urls_use_the_core_repo_rule(monkeypatch):
    calls = []

    def refuse_all(repo):
        calls.append(repo)
        raise ValueError("refused by the core rule")
    monkeypatch.setattr(config, "check_repo", refuse_all)
    with pytest.raises(ValueError, match="refused by the core rule"):
        sources.check_repo("axios/axios")
    assert urls.repo_of({"repository": "github:axios/axios"}) is None
    assert calls == ["axios/axios", "axios/axios"]
    assert interfaces.config_check_repo is not None


# ---------- Q-13d-A: a true receipt re-checks as PASS with the state it used ----------

def _recheck(r):
    from pagelog.core import store
    from pagelog.verify import recheck
    return recheck(store.read_cache(r["watch"], r["copy_filename"]), None, r)


def test_walk_and_removed_receipts_recheck_as_pass(demo, monkeypatch):
    world = demo
    world.script = axios_script()
    first = release.dispatch(AXIOS)
    assert first["package"]["last_seen"] is None and _recheck(first)["result"] == "PASS"
    world.record = _gone(json.loads(REPLAY.read_text()))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    gone = release.dispatch(AXIOS)
    assert gone["package"]["last_seen"]["versions"] == ["1.13.5", "1.13.6", "1.14.0", "1.14.1"]
    assert _recheck(gone)["result"] == "PASS"
    raw = json.dumps(gone)
    one_byte = raw.replace('"1.14.0", "1.14.1"], "flagged"', '"1.14.0", "1.14.0"], "flagged"')
    assert len(one_byte) == len(raw) and one_byte != raw   # one byte of last_seen changed
    assert _recheck(json.loads(one_byte))["result"] == "MISMATCH"


def test_a_too_many_releases_receipt_rechecks_as_pass(demo):
    world = demo
    world.record = json.loads(json.dumps(_many(21)))
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    p = flow._seen_path(w.slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
                             "flagged": []}))
    r = release.dispatch(w)
    assert r["verdict"] == "UNKNOWN" and _recheck(r)["result"] == "PASS"


def _too_many_receipt(world):
    world.record = json.loads(json.dumps(_many(21)))
    w = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
    p = flow._seen_path(w.slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
                             "flagged": []}))
    return release.dispatch(w)


def test_too_many_releases_with_another_text_rechecks_as_mismatch(demo, monkeypatch):
    r = _too_many_receipt(demo)

    def other(*a):
        raise interfaces.TooManyReleases(22, 20)
    monkeypatch.setattr(interfaces, "release_suspect", other)
    assert _recheck(r)["result"] == "MISMATCH"


def test_a_plain_value_error_with_the_same_text_rechecks_as_mismatch(demo, monkeypatch):
    r = _too_many_receipt(demo)

    def plain(*a):
        raise ValueError(r["rule"])
    monkeypatch.setattr(interfaces, "release_suspect", plain)
    assert _recheck(r)["result"] == "MISMATCH"


# ---------- TC51 additions under (b): no clean base; "still carries" ----------

def _state(watch, state):
    p = flow._seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state))
    return p


TESTPKG_W = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")


@pytest.mark.parametrize("state, add_new", [
    ({"target": "1.0.1", "rules": [], "versions": ["1.0.1"], "judged": ["1.0.1"], "flagged": ["1.0.1"]}, True),
    ({"target": "1.0.1", "rules": ["new_dependency"], "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"],
      "flagged": ["1.0.0", "1.0.1"]}, False),
])
def test_no_clean_earlier_version_gives_unknown_never_no_change(demo, state, add_new):
    world = demo
    doc = pkg()
    if add_new:   # the watch state starts after the flagged 1.0.1; 1.0.2 is new
        doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.0"], "version": "1.0.2"}
        doc["dist-tags"]["latest"] = "1.0.2"
    world.record = json.loads(json.dumps(doc))
    assert rules.no_clean_base(doc, state) and rules.check(doc, [], state) == []
    p = _state(TESTPKG_W.slug, state)
    r = release.dispatch(TESTPKG_W)
    assert r["verdict"] == "UNKNOWN" and r["rule"].startswith("no clean judged version to compare with")
    assert world.alerts[-1]["id"] == r["id"] and not world.cards and not world.model_requests
    assert json.loads(p.read_text()) == state and _recheck(r)["result"] == "PASS"


def test_no_state_first_check_is_unchanged_by_the_clean_base_rule():
    assert not rules.no_clean_base(pkg(), None)
    assert rules.check(pkg(), ["v1.0.0"], None) == rules.flags_for(pkg(), "1.0.1", ["v1.0.0"])


def test_a_kept_addition_fires_again_and_says_still_carries(demo):
    from release_world import text
    world = demo
    doc = pkg()   # 1.0.1 was flagged for `ms`; 1.0.2 keeps it
    doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.1"], "version": "1.0.2"}
    doc["dist-tags"]["latest"] = "1.0.2"
    world.record = json.loads(json.dumps(doc))
    world.tags = ["v1.0.0", "v1.0.1", "v1.0.2"]
    world.demo = {"package.json": json.dumps({"name": "d", "dependencies": {
        "pagelog-test-package": "^1.0.0"}}, indent=2) + "\n",
        "package-lock.json": json.dumps({"name": "d", "lockfileVersion": 3, "packages": {
            "": {"name": "d", "dependencies": {"pagelog-test-package": "^1.0.0"}},
            "node_modules/pagelog-test-package": synthetic_lock("1.0.0")}}, indent=2) + "\n"}
    world.runner_out = {n: t.replace('"^1.0.0"', '"1.0.0"') for n, t in world.demo.items()}
    world.script = [text("1.0.2 still carries ms from 1.0.1.", 1)]
    _state(TESTPKG_W.slug, {"target": "1.0.1", "rules": ["new_dependency"],
                            "versions": ["1.0.0", "1.0.1"], "judged": ["1.0.0", "1.0.1"], "flagged": ["1.0.1"]})
    r = release.dispatch(TESTPKG_W)
    assert r["verdict"] == "ALERT" and "new_dependency" in r["package"]["rules_fired"]
    assert "still carries ms first added in 1.0.1 (ms@2.1.3, not in 1.0.0)" in r["package"]["evidence"]
    assert r["package"]["good"] == "1.0.0"
    body = cards.get(r["package"]["card_id"]).plan["body"]
    assert "- still carries ms first added in 1.0.1 (ms\uff202.1.3, not in 1.0.0)" in body  # @ escaped
    assert _recheck(r)["result"] == "PASS"
