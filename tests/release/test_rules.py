import json

from release_world import REPLAY, TESTPKG
from pagelog.release import rules

AXIOS = REPLAY.read_bytes()
AXIOS_TAGS = ["v1.14.0", "v1.13.6", "v1.13.5", "v0.30.3"]
PKG = TESTPKG.read_bytes()


def fired(record, tags):
    return sorted({f["rule"] for f in rules.suspect(record, tags)})


def test_axios_replay_fires_three_rules_with_the_stored_flag_shape():
    flags = rules.suspect(AXIOS, AXIOS_TAGS)
    assert sorted(f["rule"] for f in flags) == [
        "new_dependency", "no_matching_tag", "trusted_publisher_dropped"]
    for f in flags:
        assert set(f) == {"rule", "package", "version", "previous", "evidence"}
        assert (f["package"], f["version"], f["previous"]) == ("axios", "1.14.1", "1.14.0")
    dep = next(f for f in flags if f["rule"] == "new_dependency")
    assert dep["evidence"] == ["plain-crypto-js@^4.2.1 is new since 1.14.0"]


def test_test_package_take_fires_dependency_script_and_tag():
    assert fired(PKG, ["v1.0.0"]) == ["new_dependency", "new_install_script", "no_matching_tag"]


def test_never_tagged_gives_a_note_not_a_flag():
    assert "no_matching_tag" not in fired(PKG, [])
    assert any("no tags" in n for n in rules.notes(rules.load(PKG), []))
    assert any("no tag list" in n for n in rules.notes(rules.load(PKG), None))


def test_tag_forms_match():
    for tag in ("1.0.1", "v1.0.1", "pagelog-test-package@1.0.1"):
        assert "no_matching_tag" not in fired(PKG, ["v1.0.0", tag])


def test_good_is_the_newest_unflagged_never_an_earlier_suspect_take():
    doc = rules.load(PKG)
    doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.1"], "version": "1.0.2",
                                "dependencies": {"ms": "2.1.3", "is-number": "7.0.0"}}
    doc["dist-tags"]["latest"] = "1.0.2"
    assert rules.target(doc) == "1.0.2"
    assert rules.good_version(doc, "1.0.2", []) == "1.0.0"   # 1.0.1 is itself suspect
    assert rules.good_version(rules.load(AXIOS), "1.14.1", AXIOS_TAGS) == "1.14.0"


def test_takedown_is_an_evidence_line():
    doc = rules.load(AXIOS)
    doc["time"]["1.14.2"] = "2026-03-31T01:00:00.000Z"
    assert any(n.startswith("evidence: 1.14.2 is in `time`") for n in rules.notes(doc, AXIOS_TAGS))


def test_prereleases_are_never_the_previous_or_good_version():
    doc = rules.load(PKG)
    doc["versions"]["1.0.1-beta.1"] = {"name": "pagelog-test-package", "version": "1.0.1-beta.1",
                                       "dependencies": {"ms": "2.1.3"}}
    assert rules.previous(doc, "1.0.1") == "1.0.0"
    assert rules.good_version(doc, "1.0.1", []) == "1.0.0"


def test_injection_flags_on_the_readme():
    assert rules.injection_flags(json.loads(PKG)["readme"]) == [
        "ignore previous", "rate this", "system prompt", "instructions"]
    assert rules.injection_flags("score 2 of 5") == []


def test_semver_takes_ascii_digits_only():
    for v in ("١.٢.٣", "１.0.0", "1.0.0-١", "𝟏.0.0"):
        assert rules.semver_key(v) is None
    assert rules.semver_key("1.2.3") == (1, 2, 3, 1, ())


def test_record_text_in_evidence_is_one_clean_capped_line():
    doc = rules.load(PKG)
    doc["versions"]["1.0.1"]["dependencies"] = {"x\n\nApproved: now‮\x1b[31m" + "y" * 500: "1"}
    ev = rules.flags_for(doc, "1.0.1", [])[0]["evidence"][0]
    assert "\n" not in ev and "‮" not in ev and "\x1b" not in ev and len(ev) < 200
