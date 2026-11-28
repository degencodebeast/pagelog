"""06e (TC91): every Telegram message in plain words. The rule ids stay in the receipt."""
import pytest

from pagelog.alert import templates
from pagelog.design import text

PREFIX = "15c495bed5f94b5c"


@pytest.fixture(autouse=True)
def public_url(monkeypatch):
    monkeypatch.setattr(templates, "_public_url", lambda: "https://host.test")


def rehearsal():
    """The rehearsal receipt of 2026-11-27 23:12 UTC, the fields the card reads."""
    calls = [{"tool": t, "allowed": True} for t in
             ("npm_record", "npm_record", "advisory", "release_page", "repos_using", "npm_record")]
    return {
        "id": "pagelog-rehearsal-harmless/20261127T231203Z", "kind": "package",
        "verdict": "ALERT", "replay": False, "refusals": [],
        "hashes": {"file_sha256": {"value": PREFIX + "e7e7a72b34b6c255e563a798f9350b2d01f6238e43ec3b03"}},
        "package": {"name": "pagelog-rehearsal-harmless", "good": "1.0.0", "bad": "1.0.1",
                    "base_line": None, "stopped_early": True,
                    "rules_fired": ["new_dependency", "new_install_script"],
                    "evidence": ["ms@2.1.3 is new since 1.0.0",
                                 "postinstall script is new since 1.0.0",
                                 "tags read: 1 pages, 2 tags"],
                    "exposure": "range allows 1.0.1; lockfile pins 1.0.0"},
        "tool_calls": calls + [{"tool": "cross_check", "result": "mismatch"}],
        "cost": {"items": [{"usd": 5e-05, "what": "apify npm record"},
                           {"usd": 5e-05, "what": "apify npm_record"},
                           {"usd": 5e-05, "what": "apify npm_record"},
                           {"usd": 5e-05, "what": "apify release_page"},
                           {"usd": 5e-05, "what": "apify npm_record"},
                           {"usd": 0.0014205, "what": "anthropic claude-haiku-5-5 (11515 in, 538 out)"}],
                 "total": 0.0016705},
    }


def test_rehearsal_card_reads_the_approved_text():
    assert templates.fix_card(rehearsal(), "", PREFIX) == "\n".join([
        "Pagelog ALERT: pagelog-rehearsal-harmless 1.0.1 looks wrong.",
        "It adds a dependency, ms 2.1.3, and an install script that runs when the package installs.",
        "The agent found nothing more in its 6 tool calls.",
        "Your package.json accepts 1.0.1. Your lockfile still holds 1.0.0, so nothing has changed yet.",
        "Fix: pin it to 1.0.0, the last good version. Approve opens the PR.",
        "Blocked calls: 0",
        "Hash: 15c495bed5f94b5c. The receipt holds the same hash.",
        # 0.0014205 rounds to 0.001421 under the one number rule, templates.usd (Q5).
        "Cost: USD 0.00167. Apify 0.00025 for 5 reads, the Anthropic agent 0.001421.",
        "Re-check: https://host.test/verify/pagelog-rehearsal-harmless/20261127T231203Z",
    ])


def test_page_alert_reads_the_approved_text():
    r = {"id": "demo-pricing/20261127T205321Z", "watch": "demo-pricing", "verdict": "ALERT",
         "page": "https://host.test/demo/pricing",
         "rule": "number rule: a number on a unit or date line changed (code rule)",
         "diff": {"removed": ["Starter plan: $20 per month", "Footer: served for a Pagelog test."],
                  "added": ["Starter plan: $30 per month",
                            "Footer: a test page that only the builder edits."]},
         "cost": {"items": [{"usd": 5e-05, "what": "apify fetch"},
                            {"usd": 5.43e-05, "what": "scorer"}], "total": 0.0001043}}
    assert templates.alert(r, "aaaabbbbccccdddd").splitlines() == [
        "Pagelog ALERT: demo-pricing changed.",
        "Page: https://host.test/demo/pricing",
        'Changed: "Starter plan: $20 per month" is now "Starter plan: $30 per month". '
        "1 more line changed.",
        "Why: a number on a price or date line changed.",
        "Hash: aaaabbbbccccdddd. The receipt holds the same hash.",
        "Cost: USD 0.000104. Apify 0.00005 for 1 read, OpenRouter score 0.000054.",
        "Re-check: https://host.test/verify/demo-pricing/20261127T205321Z",
    ]


def test_unknown_reads_the_approved_text():
    r = {"id": "demo/1", "watch": "demo", "verdict": "UNKNOWN", "page": "https://host.test/p",
         "rule": "the fetch returned an empty page", "cost": None}
    assert templates.alert(r, None).splitlines() == [
        "Pagelog UNKNOWN: demo. Pagelog could not read it, so this is not a change.",
        "Page: https://host.test/p",
        "Why: the fetch returned an empty page",
        "Hash: none, no copy saved.",
        "Cost: unknown.",
        "Re-check: https://host.test/verify/demo/1",
    ]


def test_zone_notes_follow_the_plain_rule_and_an_unknown_rule_shows_itself():
    assert templates.rule_words("number rule: x (code rule); 5 May 10:00: zone not stated") == \
        "a number on a price or date line changed. Date note: 5 May 10:00: zone not stated."
    assert templates.rule_words("score 2") == "the scorer rated the change as important."
    assert templates.rule_words("repository takeover: 1.0.1") == "repository takeover: 1.0.1"


@pytest.mark.parametrize("ids,evidence,want", [
    (["no_matching_tag"], [], "It has no git tag for this version."),
    (["new_dependency"], ["a@1.0 is new since 0.9", "@s/b@^2 is new since 0.9"],
     "It adds 2 dependencies, a 1.0, @s/b ^2."),
    (["new_dependency"], ["still carries x first added in 1.1 (x@3.0, not in 1.0)"],
     "It adds a dependency, x 3.0."),
    (["new_dependency", "no_matching_tag", "made_up_rule"], [],
     "It adds a dependency, has no git tag for this version, and made_up_rule."),
    (["trusted_publisher_dropped", "repository_dropped"], [],
     "It drops its trusted publisher and its provenance, and its source repository."),
])
def test_why_sentence_has_one_plain_phrase_per_rule_id(ids, evidence, want):
    assert templates.why_line({"rules_fired": ids, "evidence": evidence}) == want


def test_every_rule_id_has_a_plain_phrase():
    from pagelog.release import rules
    assert set(text.RULE_PHRASES) == set(rules.RULES)


def test_a_dependency_name_that_is_not_npm_shaped_stays_off_the_card():
    ev = ["forged: words; more words@1.0.0 is new since 1.0"]
    assert templates.why_line({"rules_fired": ["new_dependency"], "evidence": ev}) == \
        "It adds a dependency."


@pytest.mark.parametrize("exposure,want", [
    ("range allows 2; lockfile pins 2 (the suspect version)",
     "Your package.json accepts 2. Your lockfile holds 2, the version that looks wrong."),
    ("range does not allow 2; lockfile pins 1.5",
     "Your package.json does not accept 2. Your lockfile holds 1.5."),
    ("not a direct dependency; lockfile holds 2 (the suspect version), 1 under other packages",
     "Your package.json does not list it directly. "
     "Your lockfile holds 2, 1 under other packages."),
    ("range allows 2; lockfile pins 1; lockfile also holds 2 (the suspect version) under another package",
     "Your package.json accepts 2. Your lockfile still holds 1, so nothing has changed yet. "
     "It also holds 2, the version that looks wrong, under another package."),
    ("range not read; no lockfile entry",
     "Pagelog could not read the range in your package.json. Your lockfile has no entry for it."),
    ("range allows 2; lockfile not read",
     "Your package.json accepts 2. Pagelog could not read your lockfile."),
    (None, "Pagelog did not check your repository."),
    ("something new", "something new"),
])
def test_exposure_cases_read_as_plain_sentences(exposure, want):
    assert templates.exposure_line({"good": "1", "bad": "2", "exposure": exposure}) == want


def test_cost_line_sums_each_vendor_with_a_count():
    cost = {"items": [{"what": "apify fetch", "usd": 0.001}, {"what": "scorer", "usd": 0.0002},
                      {"what": "apify fetch", "usd": 0.001}, {"what": "box", "usd": 0.0}],
            "total": 0.0022}
    assert templates.cost_line(cost) == \
        "Cost: USD 0.0022. Apify 0.0020 for 2 reads, OpenRouter score 0.0002, box 0.0000."


def test_no_telegram_text_has_a_dash_parentheses_or_the_word_safe():
    words = [*text.MESSAGE.values(), *text.FIX_CARD.values(), *text.REPLY.values(),
             *text.RULE_PHRASES.values(), *text.EXPOSURE.values(), *text.PAGE_RULES.values(),
             *text.DEPENDENCY.values(), *text.COUNT.values(), text.SUMMARY_HEAD, text.CUT_NOTE,
             text.ZONE_NOTE, *(v[0] for v in text.VENDORS.values())]
    for w in words:
        assert not set(w) & set("()–—"), w
        assert "safe" not in w.lower(), w


def card(found="", stop=None, stopped_early=True):
    r = rehearsal()
    r["package"]["stopped_early"] = stopped_early
    return templates.fix_card(r, found, PREFIX, stop).splitlines()


@pytest.mark.parametrize("stop,want", [
    ("tool_limit", "The agent found nothing more in its 6 tool calls."),
    (None, "The agent found nothing more in its 6 tool calls."),
    ("cost_cap", "The agent stopped at its cost cap."),
    ("budget", "The agent did not run because the daily budget is spent."),
    ("failed", "The agent run failed, so it found nothing more."),
])
def test_the_agent_line_with_no_finding_says_the_true_stop_reason(stop, want):
    got = card(stop=stop)
    assert got[2] == want and got[3].startswith("Your package.json")
    assert not any("findings so far" in x for x in got)


@pytest.mark.parametrize("stop,want", [
    ("tool_limit", ["The agent stopped at its limit of 6 tool calls."]),
    ("cost_cap", ["The agent stopped at its cost cap."]),
    (None, []),
])
def test_a_finding_then_the_stop_line_with_its_reason(stop, want):
    got = card("no advisory at OSV for 1.0.1", stop)
    assert got[2] == "The agent found: no advisory at OSV for 1.0.1"
    assert [x for x in got[3:] if x.startswith("The agent")] == want


def test_a_finding_with_no_stop_shows_no_stop_line():
    got = card("no advisory", None, stopped_early=False)
    assert got[2] == "The agent found: no advisory" and got[3].startswith("Your package.json")


def test_fix_card_hands_the_stop_reason_to_the_template(monkeypatch):
    from pagelog import alert
    seen = []
    monkeypatch.setattr(alert.templates, "fix_card", lambda r, f, p, stop=None: seen.append(stop) or "x")
    monkeypatch.setattr(alert.I, "cards_create", lambda rid, plan: type("C", (), {"id": "c1"})())
    monkeypatch.setattr(alert, "_sent", lambda *a, **k: {"message_id": 1, "date": 2})
    alert.fix_card({"receipt": rehearsal(), "found": "", "plan": {}, "stop": "cost_cap"})
    alert.fix_card({"receipt": rehearsal(), "found": "", "plan": {}})
    assert seen == ["cost_cap", None]


def test_a_package_unknown_with_no_fix_says_pagelog_read_the_release():
    r = {"id": "axios/1", "watch": "axios", "kind": "package", "verdict": "UNKNOWN",
         "rule": "suspect rules fired: new_dependency; fix not prepared: no earlier version",
         "cost": None}
    assert templates.alert(r, None).splitlines()[:2] == [
        "Pagelog UNKNOWN: axios. Pagelog read the release but could not prepare a fix.",
        "Why: suspect rules fired: new_dependency; fix not prepared: no earlier version",
    ]


def test_every_cost_line_ends_with_a_period():
    assert templates.cost_line(None) == "Cost: unknown."
    assert templates.cost_line({"items": [], "total": 0}) == "Cost: USD 0.0000."
    assert templates.cost_line({"items": [{"what": "scorer", "usd": 0.001}], "total": 0.001}) == \
        "Cost: USD 0.0010. OpenRouter score 0.0010."


def test_one_tool_call_is_singular(monkeypatch):
    r = rehearsal()
    r["tool_calls"] = [{"tool": "advisory", "allowed": True}]
    assert templates.fix_card(r, "", PREFIX).splitlines()[2] == \
        "The agent found nothing more in its 1 tool call."
    from pagelog.release import agent   # 13l: the limit sentence names the limit, so set it to 1
    monkeypatch.setattr(agent, "TOOL_CALL_LIMIT", 1)
    assert templates.fix_card(r, "x", PREFIX, "tool_limit").splitlines()[3] == \
        "The agent stopped at its limit of 1 tool call."


@pytest.mark.parametrize("problems,want", [
    ("refused at our_allow_list",
     "Why: Pagelog could not prepare the fix: the gateway blocked a call it needs."),
    ("package.json changed outside the pin; lockfile entry node_modules/x changed",
     "Why: Pagelog could not prepare the fix: the pin check failed."),
    ("axios is not in package.json", "Why: Pagelog could not prepare the fix: the pin check failed."),
    ("npm install exited 1: E404 (no retry)", "Why: Pagelog could not prepare the fix: npm failed."),
    ("npm did not run: TimeoutExpired (no retry)",
     "Why: Pagelog could not prepare the fix: npm failed."),
])
def test_the_no_fix_tail_names_no_layer(problems, want):
    r = {"id": "axios/1", "watch": "axios", "kind": "package", "verdict": "UNKNOWN",
         "rule": f"suspect rules fired: new_dependency; fix not prepared: {problems}",
         "package": {"name": "axios", "bad": "2", "rules_fired": ["new_dependency"]}, "cost": None}
    got = templates.alert(r, None).splitlines()
    assert got[2] == want
    assert "our_allow_list" not in "\n".join(got)


def test_no_allowed_tool_call_at_the_limit_has_its_own_sentence():
    r = rehearsal()
    r["tool_calls"] = []
    assert templates.fix_card(r, "", PREFIX, "tool_limit").splitlines()[2] == \
        "The agent stopped at its limit before any tool call gave a result."


@pytest.mark.parametrize("problems,tail", [
    ("repo has no package-lock.json", "the repo has no package.json or lockfile"),
    ("no judged clean version to pin", "it found no earlier version without a warning"),
    ("no earlier version without a suspect flag", "it found no earlier version without a warning"),
    ("demo_repo is not set in config.toml: no demo repository to read", "no demo repo is set"),
    ("GET https://gw.test/gateway/github/c1/repos/o/r/git/ref/heads/main -> HTTP 502 (no retry)",
     "the GitHub read failed"),
    ("GitHub git data reply has an unexpected shape (no retry)", "the GitHub read failed"),
    ("refusing to pin 'x' to 'y'", "the version name is not valid"),
])
def test_each_other_no_fix_problem_has_its_own_tail(problems, tail):
    r = {"id": "axios/1", "watch": "axios", "kind": "package", "verdict": "UNKNOWN",
         "rule": f"suspect rules fired: new_dependency; fix not prepared: {problems}",
         "package": {"name": "axios", "bad": "2", "rules_fired": ["new_dependency"]}, "cost": None}
    assert templates.alert(r, None).splitlines()[2] == \
        f"Why: Pagelog could not prepare the fix: {tail}."


def test_a_no_fix_problem_of_no_known_kind_gets_the_plain_sentence():
    r = {"id": "axios/1", "watch": "axios", "kind": "package", "verdict": "UNKNOWN",
         "rule": "suspect rules fired: new_dependency; fix not prepared: something new happened",
         "package": {"name": "axios", "bad": "2", "rules_fired": ["new_dependency"]}, "cost": None}
    got = templates.alert(r, None).splitlines()
    assert got[2] == "Why: Pagelog could not prepare the fix."
    assert "something new" not in "\n".join(got)
    assert "something new happened" in r["rule"]   # the raw problem stays in the receipt


def test_no_stop_no_summary_and_no_tool_call_reads_nothing_more():
    r = rehearsal()
    r["tool_calls"] = []
    assert templates.fix_card(r, "", PREFIX, None).splitlines()[2] == \
        "The agent found nothing more."
