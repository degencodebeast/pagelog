"""TC53: a new dependency or a new install script always fires its rule; identical versions
fire nothing. 500 cases per gate run, fixed seed."""
import json

from hypothesis import given, settings, strategies as st

from pagelog.release import rules

names = st.from_regex(r"[a-z][a-z0-9-]{0,12}", fullmatch=True)
ranges = st.sampled_from(["^1.0.0", "~2.3.4", "4.2.1", "*", ">=1"])
deps = st.dictionaries(names, ranges, max_size=6)
scripts = st.dictionaries(st.sampled_from(["build", "test", "prepare", *rules.INSTALL_SCRIPTS]),
                          st.just("node x.js"), max_size=4)
publisher = st.booleans()
PROPS = settings(max_examples=500, derandomize=True, deadline=None)


def record(old: dict, new: dict, tp: bool) -> bytes:
    def meta(v, m):
        out = {"name": "pkg", "version": v, **m}
        if tp:
            out["_npmUser"] = {"name": "ci", "trustedPublisher": {"id": "github"}}
            out["dist"] = {"attestations": {"provenance": {"predicateType": "slsa"}}}
        return out
    return json.dumps({"name": "pkg", "dist-tags": {"latest": "1.0.1"},
                       "versions": {"1.0.0": meta("1.0.0", old), "1.0.1": meta("1.0.1", new)}}).encode()


@PROPS
@given(deps, scripts, publisher, names, ranges)
def test_a_new_dependency_always_fires(d, s, tp, extra, rng):
    old = {"dependencies": {k: v for k, v in d.items() if k != extra}, "scripts": s}
    new = {"dependencies": {**old["dependencies"], extra: rng}, "scripts": s}
    flags = rules.suspect(record(old, new, tp), ["v1.0.0", "v1.0.1"])
    dep = [f for f in flags if f["rule"] == "new_dependency"]
    assert len(dep) == 1 and any(e.startswith(f"{extra}@") for e in dep[0]["evidence"])


@PROPS
@given(deps, scripts, publisher, st.sampled_from(rules.INSTALL_SCRIPTS))
def test_a_new_install_script_always_fires(d, s, tp, hook):
    old = {"dependencies": d, "scripts": {k: v for k, v in s.items() if k != hook}}
    new = {"dependencies": d, "scripts": {**old["scripts"], hook: "node evil.js"}}
    flags = rules.suspect(record(old, new, tp), ["v1.0.0", "v1.0.1"])
    assert [f["rule"] for f in flags] == ["new_install_script"]


@PROPS
@given(deps, scripts, publisher)
def test_identical_versions_fire_nothing(d, s, tp):
    same = {"dependencies": d, "scripts": s}
    assert rules.suspect(record(same, same, tp), ["v1.0.0", "v1.0.1"]) == []
