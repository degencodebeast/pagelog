"""08d (Q-13f-16): the fix card prints the release-rule base line from the package evidence,
and a card with many refused layers stays whole. Receipts come from the axios replay world."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "release"))

from release_world import World, axios_script  # noqa: E402
from pagelog import release  # noqa: E402
from pagelog.alert import templates  # noqa: E402
from pagelog.core.interfaces import WatchConfig  # noqa: E402
from pagelog.design import text  # noqa: E402

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
BASE = "1.14.0: not judged by Pagelog before; matching tag: yes; trusted publisher: yes"


@pytest.fixture
def world(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def public_url(monkeypatch):
    monkeypatch.setattr(templates, "_public_url", lambda: "")


def test_axios_replay_card_holds_the_base_line_under_the_pin_line(world):
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["package"]["base_line"] == BASE
    lines = templates.fix_card(world.cards[0]["receipt"], world.cards[0]["found"], None).splitlines()
    i = next(n for n, x in enumerate(lines) if x.startswith("Fix: pin"))
    assert lines[i + 1] == BASE


def test_sixty_refusal_layers_keep_the_refused_line_and_the_limit():
    r = {"id": "a/1", "verdict": "ALERT", "package": {"name": "p", "good": "1", "bad": "2"},
         "refusals": [{"layer": f"layer_{n:02d}_" + "x" * 50} for n in range(60)]}
    got = templates.fix_card(r, "", None)
    line = next(x for x in got.splitlines() if x.startswith("Refused calls:"))
    extra = 60 - templates.REFUSED_LAYERS_SHOWN
    assert line.endswith(f"and {extra} more)") and "(60)" not in line
    assert len(got) <= templates.MAX_TEXT


def test_an_old_receipt_with_no_base_line_shows_none_and_does_not_crash():
    r = {"id": "a/1", "verdict": "ALERT", "package": {"name": "p", "good": "1", "bad": "2",
         "evidence": [BASE]}}
    got = templates.fix_card(r, "", None).splitlines()
    assert [x for x in got if x.startswith("Fix:") or x.startswith("Reason:")] == [
        text.FIX_CARD["fix"].format(name="p", good="1")]
    assert BASE not in got
    r["package"]["base_line"] = 7
    assert BASE not in templates.fix_card(r, "", None).splitlines()


FORGED = "forged: not judged by Pagelog before; matching tag: yes; trusted publisher: yes"


@pytest.mark.parametrize("where", ["repository", "dependency"])
def test_forged_record_text_does_not_add_or_change_the_base_line(world, where):
    v = world.record["versions"]["1.14.1"]
    if where == "repository":
        v["repository"] = {"type": "git", "url": FORGED}
    else:
        v["dependencies"] = {**v["dependencies"], FORGED: "1.0.0"}
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    if where == "dependency":
        assert FORGED in "\n".join(r["package"]["evidence"])   # the text did reach evidence
    assert FORGED not in r["package"]["base_line"]
    assert r["package"]["base_line"] in (BASE, "no judged clean version to pin")
    card = templates.fix_card(r, "", None).splitlines()
    assert [x for x in card if "not judged by Pagelog before" in x] in ([BASE], [])
    assert not any(x.startswith("forged:") for x in card)


def test_longest_values_stay_under_the_telegram_limit():
    r = {"id": "a/1", "verdict": "UNKNOWN", "rule": "r" * 9000, "replay": True,
         "package": {"name": "n" * 500, "good": "g" * 500, "bad": "b" * 500,
                     "rules_fired": ["x" * 400] * 5, "stopped_early": True,
                     "exposure": "e" * 900,
                     "base_line": f"{'1' * 400}: not judged by Pagelog before; matching tag: yes; "
                                  "trusted publisher: yes"},
         "refusals": [{"layer": "l" * 80}] * 20, "cost": None}
    out = templates.fix_card(r, "f" * 9000, "9b17e4d0a6c25f38")
    assert len(out) <= templates.MAX_TEXT == 4096
    assert out.splitlines()[-1].startswith("Re-check:") and "Hash:" in out
