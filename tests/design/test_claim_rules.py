"""Q-06-14: every release rule is named by one phrase of home page claim 3."""
import pytest

from pagelog.design import text
from pagelog.release import rules

CLAIM3 = dict(text.PAGE["claims"])["What a suspect release means."]
FIRST, REVIEW_SENTENCE = CLAIM3.split(". ")[0], CLAIM3.split(". ")[1]

# Names from the integration rules and from the 13f rules (repository_dropped, SOFT).
PHRASES = {
    "new_dependency": "adds a dependency",
    "new_install_script": "adds or changes an install script",
    "trusted_publisher_dropped": "drops its trusted publisher",
    "no_matching_tag": "has no matching git tag",
    "repository_changed": "changes its repository",
    "repository_dropped": "A dropped repository field",
    "version_removed": "a removed version",
}
# REVIEW only rules: SOFT in the 13f rules, `version_removed` alone before.
REVIEW_ONLY = set(getattr(rules, "SOFT", ("version_removed",))) | {"version_removed"}


@pytest.mark.parametrize("name", rules.RULES)
def test_rule_has_one_claim_phrase(name):
    assert name in PHRASES, f"rule {name} has no phrase in claim 3"
    assert CLAIM3.count(PHRASES[name]) == 1
    sentence = REVIEW_SENTENCE if name in REVIEW_ONLY else FIRST
    other = FIRST if name in REVIEW_ONLY else REVIEW_SENTENCE
    assert PHRASES[name] in sentence
    assert PHRASES[name] not in other

