"""Ticket 13f (Q-13d-D, builder decision): the repository rule splits by severity.
Changed URL, both present: full level. Dropped (base has one, new has none): REVIEW only.
Neither has one: no fire. Records: the labelled test package and the axios replay, edited
in memory per test."""
import json

import pytest

from release_world import DEMO, REPLAY, TESTPKG, text
from pagelog import release
from pagelog.core import config, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, rules, urls
from pagelog.verify import recheck


TAGS = ["v1.0.0", "v1.0.1"]
W = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
AXIOS_TAGS = ["v1.14.0", "v1.13.6", "v1.13.5", "v0.30.3"]

# Q-13f-3: (a) a lone drop is flagged, (b) it is not. `rules.DROP_ALONE` is the one switch.
SWITCH = pytest.mark.parametrize("drop_alone", [(), ("repository_dropped",)], ids=["a", "b"])


@pytest.fixture
def switch(request, monkeypatch):
    monkeypatch.setattr(rules, "DROP_ALONE", request.param)
    return request.param


def pkg():
    """1.0.1 equals 1.0.0 except the version, so no other rule fires."""
    doc = rules.load(TESTPKG.read_bytes())
    doc["versions"]["1.0.1"] = {**doc["versions"]["1.0.0"], "version": "1.0.1"}
    return doc


def fired(doc):
    return sorted({f["rule"] for f in rules.flags_for(doc, "1.0.1", TAGS)})


def test_a_changed_repository_fires_at_full_level():
    doc = pkg()
    doc["versions"]["1.0.1"]["repository"] = "github:attacker1/pkg"
    assert fired(doc) == ["repository_changed"]
    assert rules.outcome(doc, TAGS)["verdict"] == "ALERT"


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_a_dropped_repository_gives_review_and_says_repository_dropped(switch):
    doc = pkg()
    del doc["versions"]["1.0.1"]["repository"]
    flags = rules.flags_for(doc, "1.0.1", TAGS)
    assert [f["rule"] for f in flags] == ["repository_dropped"]
    assert any("repository dropped" in e for e in flags[0]["evidence"])
    out = rules.outcome(doc, TAGS)
    assert out["verdict"] == "REVIEW" and out["bad"] is None \
        and out["flagged"] == ([] if switch else ["1.0.1"])


def test_no_repository_on_either_side_does_not_fire():
    doc = pkg()
    for v in ("1.0.0", "1.0.1"):
        del doc["versions"][v]["repository"]
    assert fired(doc) == []


def test_a_base_without_a_repository_and_a_new_one_with_one_does_not_fire():
    """Q-13f-1 (assumption): only a drop or a change fires; a repository that appears does not."""
    doc = pkg()
    del doc["versions"]["1.0.0"]["repository"]
    assert fired(doc) == []


def test_a_drop_with_a_full_level_rule_gives_the_usual_alert():
    doc = pkg()
    del doc["versions"]["1.0.1"]["repository"]
    doc["versions"]["1.0.1"]["dependencies"] = {"evil": "1.0.0"}
    out = rules.outcome(doc, TAGS)
    assert fired(doc) == ["new_dependency", "repository_dropped"]
    assert out["verdict"] == "ALERT" and out["bad"] == "1.0.1"


def test_the_axios_replay_fires_exactly_its_three_rules_and_not_this_one():
    got = sorted({f["rule"] for f in rules.suspect(REPLAY.read_bytes(), AXIOS_TAGS)})
    assert got == ["new_dependency", "no_matching_tag", "trusted_publisher_dropped"]


def test_a_receipt_from_a_drop_rechecks_pass(world):
    config.set_value("demo_repo", DEMO)
    doc = json.loads(TESTPKG.read_text())
    doc["versions"]["1.0.1"] = {**doc["versions"]["1.0.0"], "version": "1.0.1"}
    del doc["versions"]["1.0.1"]["repository"]
    world.record, world.tags = doc, TAGS
    r = release.dispatch(W)
    assert r["verdict"] == "REVIEW" and r["package"]["rules_fired"] == ["repository_dropped"]
    assert recheck(store.read_cache(r["watch"], r["copy_filename"]), None, r)["result"] == "PASS"


# ---------- review fixes: text, the dropped version stays unflagged, case ----------


def _state(state):
    p = flow._seen_path(W.slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state))


def _json_pkg(drop=True):
    doc = json.loads(TESTPKG.read_text())
    doc["versions"]["1.0.1"] = {**doc["versions"]["1.0.0"], "version": "1.0.1"}
    if drop:
        del doc["versions"]["1.0.1"]["repository"]
    return doc


def test_the_rule_text_of_a_drop_alone_says_repository_dropped_only(world):
    config.set_value("demo_repo", DEMO)
    world.record, world.tags = _json_pkg(), TAGS
    r = release.dispatch(W)
    assert r["rule"] == "repository dropped: 1.0.1"


def test_a_drop_plus_a_removed_flagged_version_names_each_version_once(world):
    config.set_value("demo_repo", DEMO)
    world.record, world.tags = _json_pkg(), TAGS
    _state({"target": "1.0.0", "rules": [], "versions": ["1.0.0", "1.0.2"], "flagged": ["1.0.2"]})
    r = release.dispatch(W)
    assert r["rule"] == "version removed: 1.0.2; repository dropped: 1.0.1"


def _with_102(doc, **deps):
    doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.1"], "version": "1.0.2"}
    if deps:
        doc["versions"]["1.0.2"]["dependencies"] = deps
    doc["dist-tags"]["latest"] = "1.0.2"
    return doc


STATE = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "flagged": []}   # after the drop


def _state_after_drop():
    return rules.outcome(rules.load(json.dumps(_json_pkg())), TAGS)["flagged"]


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_a_copy_of_a_dropped_version(switch):
    """(b): the dropped version is not flagged, so its copy gives no second review. (a): it is
    flagged, the base is 1.0.0, and the copy drops again: one REVIEW per release."""
    first = rules.outcome(rules.load(json.dumps(_json_pkg())), TAGS)
    assert first["verdict"] == "REVIEW" and first["flagged"] == ([] if switch else ["1.0.1"])
    doc = _with_102(_json_pkg())
    state = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "flagged": first["flagged"]}
    out = rules.outcome(rules.load(json.dumps(doc)), TAGS + ["v1.0.2"], state)
    assert (out["verdict"], out["fired"]) == (("IGNORED", []) if switch
                                              else ("REVIEW", ["repository_dropped"]))


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_a_bad_dependency_after_a_drop_gives_alert(switch):
    """(b): the base is the dropped 1.0.1 and it is the pin target. (a): the base is 1.0.0 (the
    drop fires again, with the dependency) and the pin target is 1.0.0."""
    doc = _with_102(_json_pkg(), evil="1.0.0")
    state = {"target": "1.0.1", "versions": ["1.0.0", "1.0.1"], "flagged": _state_after_drop()}
    out = rules.outcome(rules.load(json.dumps(doc)), TAGS + ["v1.0.2"], state)
    assert out["verdict"] == "ALERT" and out["bad"] == "1.0.2"
    assert out["good"] == ("1.0.1" if switch else "1.0.0")
    assert [(f["rule"], f["previous"]) for f in out["flags"]] == (
        [("new_dependency", "1.0.1")] if switch else
        [("new_dependency", "1.0.0"), ("repository_dropped", "1.0.0")])


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_the_pin_target_with_no_state(switch):
    doc = _with_102(rules.load(json.dumps(_json_pkg())), evil="1.0.0")
    out = rules.outcome(doc, TAGS + ["v1.0.2"])
    assert out["verdict"] == "ALERT" and out["good"] == ("1.0.1" if switch else "1.0.0")


def test_github_owner_and_repo_ignore_case():
    doc = pkg()
    doc["versions"]["1.0.0"]["repository"] = "github:Example-Owner/Pagelog-Test-Package"
    assert fired(doc) == []
    doc["versions"]["1.0.0"]["repository"] = "git+https://gitlab.com/A/B.git"
    doc["versions"]["1.0.1"]["repository"] = "git+https://gitlab.com/a/b.git"
    assert fired(doc) == ["repository_changed"]


# ---------- the reference: the last version that named a repository ----------


A = "github:example-owner/pagelog-test-package"
B = "github:attacker1/pkg"
ALLTAGS = [f"v1.0.{i}" for i in range(4)]


def _series(*repos):
    """1.0.0, 1.0.1, ... equal but for `repository` (None = no field)."""
    doc = rules.load(TESTPKG.read_bytes())
    base = doc["versions"]["1.0.0"]
    doc["versions"] = {}
    for i, r in enumerate(repos):
        m = {**base, "version": f"1.0.{i}"}
        m.pop("repository", None)
        if r:
            m["repository"] = r
        doc["versions"][f"1.0.{i}"] = m
    doc["dist-tags"]["latest"] = f"1.0.{len(repos) - 1}"
    return doc


def _walk(doc, n):
    """The check run after each release from 1.0.1 on: (verdict, rules) per step."""
    out, state = [], None
    for i in range(1, n):
        part = {**doc, "versions": {k: v for k, v in doc["versions"].items()
                                    if int(k[-1]) <= i}, "dist-tags": {"latest": f"1.0.{i}"}}
        o = rules.outcome(part, ALLTAGS, state)
        out.append((o["verdict"], o["fired"], [f["evidence"] for f in o["flags"]]))
        state = {"target": f"1.0.{i}", "versions": rules.releases(part), "flagged": o["flagged"]}
    return out


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_a_none_none_b_reviews_then_nothing_then_changed_against_a(switch):
    """Under (a) the second check compares with 1.0.0 and drops again; (b) gives no fire."""
    got = _walk(_series(A, None, None, B), 4)
    assert got[0][:2] == ("REVIEW", ["repository_dropped"])
    assert got[1][:2] == (("IGNORED", []) if switch else ("REVIEW", ["repository_dropped"]))
    assert got[2][:2] == ("ALERT", ["repository_changed"])
    assert got[2][2] == [["repository attacker1/pkg differs from example-owner/pagelog-test-package at 1.0.0"]]


@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_a_none_a_reviews_then_nothing(switch):
    got = _walk(_series(A, None, A), 3)
    assert got[0][:2] == ("REVIEW", ["repository_dropped"]) and got[1][:2] == ("IGNORED", [])


def test_a_b_b_fires_on_both_b_versions_each_against_a_and_the_repeat_says_still():
    doc = _series(A, B, B)
    ev = {v: [f for f in rules.flags_for(doc, v, ALLTAGS) if f["rule"] == "repository_changed"]
          for v in ("1.0.1", "1.0.2")}
    assert ev["1.0.1"][0]["evidence"] == [
        "repository attacker1/pkg differs from example-owner/pagelog-test-package at 1.0.0"]
    assert ev["1.0.2"][0]["evidence"] == ["repository still attacker1/pkg, first changed in 1.0.1"]


def test_the_same_repository_in_other_spellings_does_not_fire():
    for old, new in [("git+https://github.com/x/y.git", "github:x/y"),
                     ({"type": "git", "url": "git@github.com:x/y.git"}, "https://github.com/X/Y"),
                     ("git+ssh://git@github.com/x/y.git", "x/y"),
                     ("https://GitLab.com/a/b.git/", "git@gitlab.com:a/b.git"),
                     ("gitlab:a/b", "git+https://gitlab.com/a/b")]:
        assert fired(_series(old, new)) == [], (old, new)
    assert fired(_series("https://gitlab.com/a/b", "https://gitlab.com/A/b")) == ["repository_changed"]


# ---------- one walk for the references: same results as the slow path ----------

def _slow_ref(doc, version, tags):
    """The reference found by a scan below `version` for each version (the first build), with
    the first release after it that names this version's repository."""
    key, ref = rules.semver_key(version), None
    for c in rules.releases(doc):
        if rules.semver_key(c) >= key:
            break
        if rules._repo(doc["versions"][c]) and not [
                f for f in rules._flags(doc, c, tags, None, None, ref) if f["rule"] not in rules.SOFT]:
            ref = (c, doc["versions"][c], None)
    if ref:
        k = rules._key(doc["versions"][version])
        first = next(x for x in rules.releases(doc) if rules.semver_key(x) > rules.semver_key(ref[0])
                     and rules._key(doc["versions"][x]) == k)
        ref = (*ref[:2], first)
    return ref


def test_the_walk_gives_the_same_flags_and_pin_target_as_the_slow_path():
    doc = _series(A, None, B, B, None, A, "gitlab:a/b", None, A, B)
    doc["versions"]["1.0.5"]["dependencies"] = {"evil": "1"}
    doc["versions"]["1.0.8"]["scripts"] = {"postinstall": "x"}
    tags = [f"v1.0.{i}" for i in range(10) if i != 6]
    for v in rules.releases(doc):
        slow = rules._flags(doc, v, tags, None, None, _slow_ref(doc, v, tags)
                            if rules._repo(doc["versions"][v]) else None)
        assert rules.flags_for(doc, v, tags) == slow, v
        assert rules.flags_for(doc, v, tags, refs=rules._refs(doc, tags)) == slow, v


# ---------- two checks in a row (E1, E2) and the tag read ----------

@pytest.mark.parametrize("switch", [(), ("repository_dropped",)], ids=["a", "b"], indirect=True)
def test_two_checks_a_drop_then_a_new_url_fires_against_the_last_named_and_reads_the_tags(
        world, switch, monkeypatch):
    config.set_value("demo_repo", DEMO)
    doc = json.loads(TESTPKG.read_text())
    base = doc["versions"]["1.0.0"]
    doc["versions"] = {"1.0.0": base, "1.0.1": {**base, "version": "1.0.1"}}
    world.record, world.tags = doc, TAGS + ["v1.0.2", "v1.0.3"]
    _state({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "flagged": []})
    drop = {**base, "version": "1.0.2"}
    del drop["repository"]
    doc["versions"]["1.0.2"] = drop
    doc["dist-tags"]["latest"] = "1.0.2"
    r1 = release.dispatch(W)
    assert r1["verdict"] == "REVIEW" and r1["package"]["rules_fired"] == ["repository_dropped"]
    world.calls.clear()
    doc["versions"]["1.0.3"] = {**drop, "version": "1.0.3", "repository": "github:attacker1/pagelog-test-package"}
    doc["dist-tags"]["latest"] = "1.0.3"
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    world.script = [text("1.0.3 changes the repository.", 1)]
    r2 = release.dispatch(W)
    assert r2["package"]["rules_fired"] == ["repository_changed"]
    assert any("example-owner/pagelog-test-package" in c and "/tags" in c for c in world.calls)
    ev = r2["package"]["evidence"]
    assert urls.release_page_urls(doc, {"target": "1.0.2", "versions": ["1.0.0", "1.0.1", "1.0.2"],
                                        "flagged": [] if switch else ["1.0.2"]})[0] == \
        "https://github.com/example-owner/pagelog-test-package/releases"
    assert any("differs from example-owner/pagelog-test-package at 1.0.1" in e for e in ev)


def test_host_case_a_tree_path_and_a_trailing_space_still_name_the_github_repository():
    for raw in ("https://GitHub.com/A/B", "https://github.com/A/B/tree/main", "git+https://github.com/A/B.git ",
                "https://github.com/A/B/"):
        assert rules._repo({"repository": raw}) == "A/B", raw
        assert rules._key({"repository": raw}) == rules._key({"repository": "github:a/b"})


# ---------- speed: no sort per fire; dot segments never resolve ----------

def _moving(n, every):
    """n releases; the repository moves to a new owner every `every` releases."""
    repos = [f"github:owner{i // every}/pkg" for i in range(n)]
    return _series(*repos)


def test_the_number_of_sorts_does_not_grow_with_the_history(monkeypatch):
    calls = []
    real = rules.releases
    monkeypatch.setattr(rules, "releases", lambda d: calls.append(1) or real(d))
    counts = []
    for n in (60, 240):
        doc = _moving(n, 5)
        del calls[:]
        out = rules.outcome(doc, [f"v1.0.{i}" for i in range(n)])
        assert "repository_changed" in out["fired"]
        counts.append(len(calls))
    assert counts[0] == counts[1], counts


def test_a_dot_segment_is_never_resolved():
    for raw in ("https://github.com/x/y/../../attacker/z", "https://github.com/x/y/%2e%2e/z",
                "https://github.com/x/y/%2E%2E", "https://gitlab.com/x/y/./z", "gitlab:x/../y"):
        assert rules._key({"repository": raw}) != rules._key({"repository": "github:x/y"}), raw
    assert rules._repo({"repository": "https://github.com/x/y/../../attacker/z"}).startswith("https://")


# ---------- poisoning: a low version nobody uses must not become the reference ----------

POISON = "the reference rule for a low, never-used version waits on the controller"


def _poison_doc(*, last_dep=False):
    doc = json.loads(TESTPKG.read_text())
    base = doc["versions"]["1.0.0"]
    doc["versions"] = {"0.0.1": {**base, "version": "0.0.1", "repository": B},
                       "1.0.0": base, "1.0.1": {**base, "version": "1.0.1"},
                       "1.0.2": {**base, "version": "1.0.2", "repository": B}}
    if last_dep:
        doc["versions"]["1.0.2"]["dependencies"] = {"evil": "1.0.0"}
    doc["dist-tags"]["latest"] = "1.0.2"
    return doc


def _tag_calls(world):
    return [c for c in world.calls if "/tags" in c]


@pytest.mark.xfail(strict=True, reason=POISON)
def test_poison_single_check_a_low_version_with_the_attackers_repository(world):
    config.set_value("demo_repo", DEMO)
    world.record = _poison_doc()
    world.tags = [f"v{v}" for v in world.record["versions"]]
    _state({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "flagged": []})
    world.script = [text("the repository moved.", 1)]
    r = release.dispatch(W)
    assert "repository_changed" in r["package"]["rules_fired"]
    assert any("example-owner/pagelog-test-package" in c for c in _tag_calls(world))
    assert r["package"]["good"] != "0.0.1"


@pytest.mark.xfail(strict=True, reason=POISON)
def test_poison_two_checks_the_low_version_first_then_the_move_with_a_bad_dependency(
        world, monkeypatch):
    config.set_value("demo_repo", DEMO)
    full = _poison_doc(last_dep=True)
    world.record = {**full, "versions": {k: v for k, v in full["versions"].items() if k != "1.0.2"},
                    "dist-tags": {"latest": "1.0.1"}}
    world.tags = [f"v{v}" for v in full["versions"]]
    _state({"target": "1.0.1", "rules": [], "versions": ["1.0.0", "1.0.1"], "flagged": []})
    release.dispatch(W)
    world.calls.clear()
    world.record = full
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    world.script = [text("the repository moved.", 1)]
    r = release.dispatch(W)
    assert "repository_changed" in r["package"]["rules_fired"]
    assert any("example-owner/pagelog-test-package" in c for c in _tag_calls(world))
    assert r["package"]["good"] != "0.0.1"
