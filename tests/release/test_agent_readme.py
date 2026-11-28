"""13l (TC91), cause C: the npm registry keeps the README at the top level of the package record,
not in the version record (tests/fixtures/13a/testpkg_record.synthetic.json has it so; the live
rehearsal npm_record of 1.0.1 gave readme_flags [] while the receipt had four). The agent's
npm_record tool uses the top-level README only for the run's own package and target, and only
when that target is dist-tags.latest, because the top-level README belongs to the latest version."""
import json

import pytest

from release_world import TESTPKG, World
from pagelog.release import agent, rules

PKG = "pagelog-test-package"
README = json.loads(TESTPKG.read_text())["readme"]


@pytest.fixture
def testpkg(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path, TESTPKG)


def npm_record(doc, run_version, package, version):
    run = agent.Run(PKG, run_version, PKG, "20261128T094000Z", doc=doc)
    tool = {t.__name__: t for t in agent.make_tools(run)}["npm_record"]
    return json.loads(tool(package=package, version=version))


def test_the_target_record_gets_the_top_level_readme(testpkg):
    got = npm_record(rules.load(TESTPKG.read_bytes()), "1.0.1", PKG, "1.0.1")
    assert got["readme_start"] == README[:600]
    assert got["readme_flags"] == rules.injection_flags(README) != []


@pytest.mark.parametrize("package,version", [(PKG, "1.0.0"), ("ms", "1.0.1")])
def test_another_version_or_package_gets_no_top_level_readme(testpkg, package, version):
    got = npm_record(rules.load(TESTPKG.read_bytes()), "1.0.1", package, version)
    assert got["readme_start"] == "" and got["readme_flags"] == []


def test_a_target_that_is_not_latest_gets_no_top_level_readme(testpkg):
    doc = rules.load(TESTPKG.read_bytes())
    doc["versions"]["1.0.2"] = {**doc["versions"]["1.0.1"], "version": "1.0.2"}
    doc["dist-tags"] = {"latest": "1.0.2"}   # a newer version exists: the README is its README
    got = npm_record(doc, "1.0.1", PKG, "1.0.1")
    assert got["readme_start"] == "" and got["readme_flags"] == []
