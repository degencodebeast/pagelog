"""08d (Q-13f-16): the fix card prints the release-rule base line from the package evidence,
and an UNKNOWN card prints its reason. Receipts come from the axios replay world."""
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
    assert BASE in r["package"]["evidence"]
    lines = templates.fix_card(world.cards[0]["receipt"], world.cards[0]["found"], None).splitlines()
    i = next(n for n, x in enumerate(lines) if x.startswith("Fix: pin"))
    assert lines[i + 1] == BASE


def test_unknown_card_holds_its_reason(world):
    world.tags = [t for t in world.tags if t != "v1.14.0"]
    world.script = axios_script()
    r = release.dispatch(AXIOS)
    assert r["verdict"] == "UNKNOWN" and "no judged clean version to pin" in r["rule"]
    lines = templates.fix_card(r, "", None).splitlines()
    assert text.MESSAGE["reason"].format(reason=r["rule"]) in lines
    assert "no judged clean version to pin" in r["package"]["evidence"]
    assert "no judged clean version to pin" in lines


def test_a_card_with_no_base_line_is_unchanged():
    r = {"id": "a/1", "verdict": "ALERT", "package": {"name": "p", "good": "1", "bad": "2"}}
    assert [x for x in templates.fix_card(r, "", None).splitlines()
            if x.startswith("Fix:") or x.startswith("Reason:")] == [
        text.FIX_CARD["fix"].format(name="p", good="1")]


def test_longest_values_stay_under_the_telegram_limit():
    r = {"id": "a/1", "verdict": "UNKNOWN", "rule": "r" * 9000, "replay": True,
         "package": {"name": "n" * 500, "good": "g" * 500, "bad": "b" * 500,
                     "rules_fired": ["x" * 400] * 5, "stopped_early": True,
                     "exposure": "e" * 900,
                     "evidence": [f"{'1' * 400}: not judged by Pagelog before; matching tag: yes; "
                                  "trusted publisher: yes"]},
         "refusals": [{"layer": "l" * 80}] * 20, "cost": None}
    out = templates.fix_card(r, "f" * 9000, "9b17e4d0a6c25f38")
    assert len(out) <= templates.MAX_TEXT == 4096
    assert out.splitlines()[-1].startswith("Re-check:") and "Hash:" in out
