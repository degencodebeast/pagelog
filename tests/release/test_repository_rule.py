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
    assert out["verdict"] == "REVIEW" and out["bad"] is None and out["flagged"] == ["1.0.1"]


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
