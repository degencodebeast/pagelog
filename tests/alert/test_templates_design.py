"""08b: the alert templates show the final words and line order from pagelog/design."""
import json

import pytest

from pagelog.alert import templates
from pagelog.core import config
from pagelog.design import text

M, F = text.MESSAGE, text.FIX_CARD
PREFIX = "9b17e4d0a6c25f38"


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    return tmp_path


def page(verdict="ALERT", **kw):
    return {"id": "sample-cloud-pricing/20261127T080011Z", "watch": "sample-cloud-pricing",
            "verdict": verdict, "page": "https://sample.test/pricing",
            "rule": "number rule (price)",
            "diff": {"removed": ["$0.40 per million executions"],
                     "added": ["$0.50 per million executions"]},
            "cost": {"items": [{"what": "apify fetch", "usd": 0.002},
                               {"what": "scorer", "usd": 0.0003}], "total": 0.0023}, **kw}


def package(**kw):
    return {"id": "sample-dates/20261127T091207Z", "watch": "@sample/dates", "verdict": "ALERT",
            "replay": True,
            "package": {"name": "@sample/dates", "good": "2.4.0", "bad": "2.4.1",
                        "rules_fired": ["new_dependency", "no_matching_tag"],
                        "stopped_early": True, "exposure": "range allows 2.4.1; lockfile pins 2.4.0"},
            "refusals": [{"layer": "our_allow_list"}],
            "cost": {"items": [{"what": "apify npm_record", "usd": 0.002},
                               {"what": "apify release_page", "usd": 0.002},
                               {"what": "anthropic claude-haiku-5-5 (900 in, 120 out)",
                                "usd": 0.0028}], "total": 0.0068}, **kw}


def recheck(rid):
    return M["recheck"].format(public_url="", receipt_id=rid)


def test_alert_lines_and_order_come_from_design():
    got = templates.alert(page(), PREFIX).splitlines()
    want = {
        "head": M["head"].format(verdict="ALERT", watch="sample-cloud-pricing"),
        "page": M["page"].format(page="https://sample.test/pricing"),
        "changed": M["changed"].format(removed="$0.40 per million executions",
                                       added="$0.50 per million executions", more=""),
        "rule": M["rule"].format(rule="number rule (price)"),
        "hash": M["hash"].format(prefix=PREFIX),
        "cost": M["cost_items"].format(total="0.0023",
                                       items="Apify 0.0020 for 1 read, OpenRouter score 0.0003"),
        "recheck": recheck("sample-cloud-pricing/20261127T080011Z"),
    }
    assert got == [want[k] for k in text.ALERT_ORDER if k != "replay"]
    assert "Cost: USD 0.0023. Apify 0.0020 for 1 read, OpenRouter score 0.0003." in got


def test_unknown_lines_and_order_come_from_design():
    r = page("UNKNOWN", rule=None, page=None, cost=None)
    got = templates.alert(r, None).splitlines()
    want = {
        "head": M["head_unknown"].format(watch="sample-cloud-pricing"),
        "reason": M["reason"].format(reason=text.EMPTY["rule"]),
        "hash": M["no_hash"],
        "cost": M["cost_unknown"],
        "recheck": recheck("sample-cloud-pricing/20261127T080011Z"),
    }
    assert got == [want[k] for k in text.UNKNOWN_ORDER if k not in ("replay", "page", "rules_fired")]


def test_fix_card_lines_and_order_come_from_design():
    got = templates.fix_card(package(), "no advisory", PREFIX, "cost_cap").splitlines()
    want = {
        "replay": F["replay"],
        "suspect": F["suspect"].format(name="@sample/dates", bad="2.4.1"),
        "rules_fired": "It adds a dependency, and has no git tag for this version.",
        "agent_found": F["agent_found"].format(found="no advisory"),
        "stopped_early": F["stopped_early"],
        "your_repo": "Your package.json accepts 2.4.1. Your lockfile still holds 2.4.0, so "
                     "nothing has changed yet.",
        "fix": F["fix"].format(good="2.4.0"),
        "refused": F["refused_layers"].format(count=1, layers="our_allow_list"),
        "hash": M["hash"].format(prefix=PREFIX),
        "cost": "Cost: USD 0.0068. Apify 0.0040 for 2 reads, the Anthropic agent 0.0028.",
        "recheck": recheck("sample-dates/20261127T091207Z"),
    }
    assert got == [want[k] for k in text.FIX_CARD_ORDER]


def test_fix_card_empty_values_use_design_words():
    r = package(replay=False, refusals=[], package={"name": "x", "good": "1", "bad": "2"})
    got = templates.fix_card(r, "", None).splitlines()
    assert F["rules_fired"].format(rules=text.EMPTY["rules_fired"]) in got
    assert text.EXPOSURE[text.EMPTY["exposure"]] in got
    assert F["refused"].format(count=0) in got
    assert F["replay"] not in got and F["stopped_early"] not in got


def test_buttons_and_reply_come_from_design():
    assert (templates.APPROVE, templates.DECLINE) == (text.BUTTONS["approve"],
                                                     text.BUTTONS["decline"])
    assert templates.confirm_pr("https://github.test/o/r/pull/7") == \
        text.REPLY["approved"].format(pr_url="https://github.test/o/r/pull/7")


def test_cost_item_without_a_name_shows_the_design_word():
    line = templates.cost_line({"items": [{"usd": 0.001}], "total": 0.001})
    assert line == M["cost_items"].format(total="0.0010", items=f"{text.NO_NAME} 0.0010")
    assert templates.cost_line({"items": [], "total": 0}) == M["cost"].format(total="0.0000")


def test_no_public_url_keeps_the_relative_recheck_link(home):
    # Q-08b-3: public_url defaults to "", so the link stays relative.
    assert config.load().public_url == ""
    assert templates.recheck_line("a/b", "") == "Re-check: /verify/a/b"
    assert templates.alert(page(), None).splitlines()[-1] == \
        "Re-check: /verify/sample-cloud-pricing/20261127T080011Z"


def test_public_url_from_config_goes_in_the_recheck_link(home):
    config.set_value("public_url", "https://host.test")
    assert templates.alert(page(), None).splitlines()[-1] == \
        "Re-check: https://host.test/verify/sample-cloud-pricing/20261127T080011Z"
    assert templates.fix_card(package(), "", None).splitlines()[-1] == \
        "Re-check: https://host.test/verify/sample-dates/20261127T091207Z"
    assert templates.summary("2026-11-27", [page("REVIEW")], []).splitlines()[-1] == \
        "Re-check: https://host.test/verify/sample-cloud-pricing/20261127T080011Z"


@pytest.mark.parametrize("bad", [
    "http://host.test", "https://host.test/", "https://host.test\nALERT: fake\nHash: 0000",
    "https://host .test", "https://host.test/a?b=1", "https://host.test/a#b",
    "https://" + "a" * 193])
def test_bad_public_url_fails_on_set_and_on_load(home, bad):
    with pytest.raises(ValueError, match="public_url must start with https://"):
        config.set_value("public_url", bad)
    config.path().write_text(f"public_url = {json.dumps(bad)}\n")
    with pytest.raises(ValueError, match="public_url must start with https://"):
        config.load()


@pytest.mark.parametrize("bad", ["0", "false"])
def test_non_string_public_url_fails_on_set_and_on_load(home, bad):
    with pytest.raises(ValueError, match="public_url must start with https://"):
        config.set_value("public_url", bad)
    config.path().write_text(f"public_url = {bad}\n")
    with pytest.raises(ValueError, match="public_url must start with https://"):
        config.load()


@pytest.mark.parametrize("good", [
    "https://host.test", "https://a.b-c.test:8443", "https://host.test/p_1/x.y~z-w",
    "https://" + "a" * 192])
def test_good_public_url_is_accepted(home, good):
    config.set_value("public_url", good)
    assert config.load().public_url == good


@pytest.mark.parametrize("order", [text.ALERT_ORDER, text.UNKNOWN_ORDER, text.FIX_CARD_ORDER])
def test_each_design_order_ends_with_the_fixed_tail(order):
    # _lay_out never cuts these lines; a design order that moves them must fail here.
    assert order[-len(templates.FIXED):] == templates.FIXED
    assert not set(order[:-len(templates.FIXED)]) & set(templates.FIXED)
