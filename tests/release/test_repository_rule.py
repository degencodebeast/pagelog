"""Ticket 13f (Q-13d-D, builder decision): the repository rule splits by severity.
Changed URL, both present: full level. Dropped (base has one, new has none): REVIEW only.
Neither has one: no fire. Records: the labelled test package and the axios replay, edited
in memory per test."""
import json

import pytest

from release_world import DEMO, REPLAY, TESTPKG
from pagelog import release
from pagelog.core import config, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import flow, rules
from pagelog.verify import recheck

TAGS = ["v1.0.0", "v1.0.1"]
W = WatchConfig(slug="pagelog-test-package", kind="npm", npm_package="pagelog-test-package")
AXIOS_TAGS = ["v1.14.0", "v1.13.6", "v1.13.5", "v0.30.3"]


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


def test_a_dropped_repository_gives_review_and_says_repository_dropped():
    doc = pkg()
    del doc["versions"]["1.0.1"]["repository"]
    flags = rules.flags_for(doc, "1.0.1", TAGS)
    assert [f["rule"] for f in flags] == ["repository_dropped"]
    assert any("repository dropped" in e for e in flags[0]["evidence"])
    out = rules.outcome(doc, TAGS)
    assert out["verdict"] == "REVIEW" and out["bad"] is None and out["flagged"] == []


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


def test_a_dropped_version_is_not_flagged_so_a_copy_of_it_gives_no_second_review():
    first = rules.outcome(rules.load(json.dumps(_json_pkg())), TAGS)
    assert first["verdict"] == "REVIEW" and first["flagged"] == []
    doc = _with_102(_json_pkg())
    out = rules.outcome(rules.load(json.dumps(doc)), TAGS + ["v1.0.2"], STATE)
    assert out["flags"] == [] and out["verdict"] == "IGNORED"


def test_a_bad_dependency_after_a_drop_gives_alert_against_the_dropped_version():
    doc = _with_102(_json_pkg(), evil="1.0.0")
    out = rules.outcome(rules.load(json.dumps(doc)), TAGS + ["v1.0.2"], STATE)
    assert out["verdict"] == "ALERT" and out["bad"] == "1.0.2"
    assert [(f["rule"], f["previous"]) for f in out["flags"]] == [("new_dependency", "1.0.1")]
    assert out["good"] == "1.0.1"   # the dropped version can be the pin target


def test_the_pin_target_may_be_the_dropped_version_with_no_state():
    doc = _with_102(rules.load(json.dumps(_json_pkg())), evil="1.0.0")
    out = rules.outcome(doc, TAGS + ["v1.0.2"])
    assert out["verdict"] == "ALERT" and out["good"] == "1.0.1"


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


def test_a_none_none_b_reviews_then_nothing_then_changed_against_a():
    got = _walk(_series(A, None, None, B), 4)
    assert got[0][:2] == ("REVIEW", ["repository_dropped"])
    assert got[1][:2] == ("IGNORED", [])
    assert got[2][:2] == ("ALERT", ["repository_changed"])
    assert got[2][2] == [["repository attacker1/pkg differs from example-owner/pagelog-test-package at 1.0.0"]]


def test_a_none_a_reviews_then_nothing():
    got = _walk(_series(A, None, A), 3)
    assert got[0][:2] == ("REVIEW", ["repository_dropped"]) and got[1][:2] == ("IGNORED", [])


def test_a_b_b_fires_on_both_b_versions_each_against_a():
    doc = _series(A, B, B)
    for v in ("1.0.1", "1.0.2"):
        f = [f for f in rules.flags_for(doc, v, ALLTAGS) if f["rule"] == "repository_changed"]
        assert f and f[0]["evidence"][0].endswith("example-owner/pagelog-test-package at 1.0.0")
