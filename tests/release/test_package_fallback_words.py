"""06e review G and H: a package message that is not a fix card still reads in plain words.
G: the fix card cannot be sent, so dispatch sends the plain alert. H: the pin plan is refused,
so the receipt is a package UNKNOWN with no fix. The rule ids stay in the receipt."""
from release_world import REPLAY, axios_script
from pagelog import release
from pagelog.alert import templates
from pagelog.core import interfaces
from pagelog.core.interfaces import WatchConfig
from pagelog.design import text

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")


def lines(r):
    return templates.alert(r, None).splitlines()


def test_g_a_card_that_cannot_be_built_falls_back_to_plain_package_words(world, monkeypatch):
    def bad_card(_):
        raise ValueError("a receipt the card cannot use")
    monkeypatch.setattr(interfaces, "alert_fix_card", bad_card)
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    sent = world.alerts[-1]
    assert sent["id"] == r["id"] and "new_dependency" in r["rule"]   # the ids stay in the receipt
    got = lines(sent)
    assert got[0] == "REPLAY of a saved record, not a live check."
    assert got[1] == "Pagelog ALERT: axios 1.14.1 looks wrong."
    assert got[3] == templates.why_line(sent["package"]) and got[3].startswith("It adds a dependency")
    assert not any(rule in "\n".join(got) for rule in text.RULE_PHRASES)


def test_h_a_refused_pin_plan_gives_the_no_fix_head_and_plain_rule_words(world, monkeypatch):
    world.refuse[r"/repos/example-owner/demo-app/git/"] = "endpoint is not in allowed list"
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    world.script = axios_script()
    r = release.dispatch(AXIOS, replay=str(REPLAY))
    assert r["verdict"] == "UNKNOWN" and "fix not prepared" in r["rule"]
    got = lines(world.alerts[-1])
    assert got[0] == "REPLAY of a saved record, not a live check."
    assert got[1] == "Pagelog UNKNOWN: axios. Pagelog read the release but could not prepare a fix."
    assert got[3] == templates.why_line(r["package"]) and got[3].startswith("It adds a dependency")
    assert got[4] == "Why: Pagelog could not prepare the fix: the gateway blocked a call it needs."
    assert not any(rule in "\n".join(got) for rule in text.RULE_PHRASES)
