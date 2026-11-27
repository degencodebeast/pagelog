"""Q-06-14: every release rule is named by one phrase of home page claim 3."""
import pytest

from pagelog.design import text
from pagelog.release import rules

CLAIM3 = dict(text.PAGE["claims"])["What a suspect release means."]
FIRST, DROPPED, REMOVED = CLAIM3.split(". ")[:3]

# Names from the integration rules and from the 13f rules (repository_dropped, SOFT).
PHRASES = {
    "new_dependency": "adds a dependency",
    "new_install_script": "adds or changes an install script",
    "trusted_publisher_dropped": "drops its trusted publisher",
    "no_matching_tag": "has no matching git tag",
    "repository_changed": "changes its repository",
    "repository_dropped": "A dropped repository field",
    "version_removed": "A removed version",
}
# REVIEW only rules: SOFT in the 13f rules, `version_removed` alone before.
REVIEW_ONLY = set(getattr(rules, "SOFT", ("version_removed",)))


@pytest.mark.parametrize("name", rules.RULES)
def test_rule_has_one_claim_phrase(name):
    assert name in PHRASES, f"rule {name} has no phrase in claim 3"
    assert CLAIM3.count(PHRASES[name]) == 1
    sentences = [FIRST, DROPPED, REMOVED]
    own = sentences[{"repository_dropped": 1, "version_removed": 2}.get(name, 0)]
    assert PHRASES[name] in own
    assert not any(PHRASES[name] in x for x in sentences if x is not own)
    assert (name in REVIEW_ONLY) == (own is not FIRST)



def _removed_outcome(flagged):
    """Run the rules: 1.2.0 was seen at the last check and is gone now."""
    doc = {"name": "pkg", "dist-tags": {"latest": "1.1.0"},
           "versions": {"1.0.0": {"name": "pkg", "version": "1.0.0"},
                        "1.1.0": {"name": "pkg", "version": "1.1.0"}}}
    last = {"target": "1.1.0", "versions": ["1.0.0", "1.1.0", "1.2.0"], "flagged": flagged,
            "judged": ["1.0.0", "1.1.0"]}
    return rules.outcome(doc, ["v1.0.0", "v1.1.0"], last)


def test_claim_names_every_level_version_removed_can_return():
    review, alert = _removed_outcome([]), _removed_outcome(["1.2.0"])
    assert review["fired"] == alert["fired"] == ["version_removed"]
    assert (review["verdict"], alert["verdict"]) == ("REVIEW", "ALERT")
    assert "review" in REMOVED and "alert" in REMOVED and "flagged" in REMOVED


@pytest.mark.parametrize("drop_alone", [("repository_dropped",), ()])
def test_claim_names_the_level_repository_dropped_returns(monkeypatch, drop_alone):
    monkeypatch.setattr(rules, "DROP_ALONE", drop_alone, raising=False)
    repo = {"type": "git", "url": "git+https://github.com/o/pkg.git"}
    doc = {"name": "pkg", "dist-tags": {"latest": "1.1.0"},
           "versions": {"1.0.0": {"name": "pkg", "version": "1.0.0", "repository": repo},
                        "1.1.0": {"name": "pkg", "version": "1.1.0"}}}
    last = {"target": "1.0.0", "versions": ["1.0.0"], "flagged": [], "judged": ["1.0.0"]}
    out = rules.outcome(doc, ["v1.0.0", "v1.1.0"], last)
    assert out["fired"] == ["repository_dropped"]
    assert out["verdict"] == "REVIEW"
    assert "review" in DROPPED and "never an alert alone" in DROPPED
