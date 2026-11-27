"""Ticket 20b, Q-03-5: npm's placeholder 0.0.0-stage (no repository) sits next to 1.0.0. It is never
the base, the previous or judged. 1.0.1 still gives ALERT against 1.0.0, and a clean 1.0.4 stays silent."""
from test_clean_release_silent import SLUG, W, _at, _record, _state, _world, release, rules, text

STAGE = "0.0.0-stage"
NOTE = "note: no tag list was read, so the tag rule did not run"


def _with_placeholder(*versions):
    doc = _record(*versions)
    doc["versions"] = {STAGE: {
        "name": "pagelog-test-package-harmless", "version": STAGE,
        "description": "Temporary package placeholder for staged publishing",
        "dist": {"tarball": "https://registry.npmjs.org/x/-/x-0.0.0-stage.tgz"}}, **doc["versions"]}
    doc["time"][STAGE] = "2026-11-27T09:00:00.000Z"
    return doc


def _check(world, monkeypatch, versions, tags, hhmm, script=()):
    world.record, world.tags, world.script = _with_placeholder(*versions), tags, list(script)
    _at(monkeypatch, hhmm)
    before = (len(world.cards), len(world.alerts), len(world.telegram))
    r = release.dispatch(W)
    print(hhmm, r["verdict"], "|", r["rule"], "|", r["package"]["rules_fired"], "| tags", r["tags"])
    return r, (len(world.cards), len(world.alerts), len(world.telegram)) == before


def test_placeholder_is_never_a_base_and_the_clean_release_stays_silent(monkeypatch, tmp_path):
    world = _world(monkeypatch, tmp_path)

    # (a) first check: no state; previous() skips the prerelease, so there is no base and no tag read
    r, silent = _check(world, monkeypatch, ["1.0.0"], ["v1.0.0"], "09:40")
    assert r["verdict"] == "IGNORED" and r["package"]["rules_fired"] == [] and silent and r["alert"] is None
    assert r["tags"] is None and NOTE in r["package"]["evidence"]
    s = _state()
    assert s["judged"] == ["1.0.0"] and s["versions"] == [STAGE, "1.0.0"] and s["flagged"] == []
    assert rules.previous(_with_placeholder("1.0.0"), "1.0.0") is None

    # (b) the bad 1.0.1: base 1.0.0, tags read for 1.0.0's repository, one card
    doc = _with_placeholder("1.0.0", "1.0.1")
    assert rules.base(doc, _state()) == "1.0.0" and rules.previous(doc, "1.0.1") == "1.0.0"
    r, _ = _check(world, monkeypatch, ["1.0.0", "1.0.1"], ["v1.0.0"], "10:40", [text("1.0.1 checked.", 1)])
    assert r["verdict"] == "ALERT"
    assert r["package"]["rules_fired"] == ["new_dependency", "new_install_script", "no_matching_tag"]
    assert r["tags"] == ["v1.0.0"] and len(world.cards) == 1
    s = _state()
    assert s["flagged"] == ["1.0.1"] and s["judged"] == ["1.0.0"] and STAGE not in s["judged"]

    # (c) the clean 1.0.4: silent, as in the 20b test
    r, silent = _check(world, monkeypatch, ["1.0.0", "1.0.1", "1.0.4"], ["v1.0.0", "v1.0.1", "v1.0.4"], "15:40")
    assert r["verdict"] == "IGNORED" and r["package"]["rules_fired"] == [] and silent and r["alert"] is None
    s = _state()
    assert s["judged"] == ["1.0.0", "1.0.4"] and s["flagged"] == ["1.0.1"] and s["rules"] == []
    assert len(world.cards) == 1
