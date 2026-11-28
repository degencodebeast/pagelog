"""13m: an unexpected exception inside the agent run (a fake model reply, a tool, or our own code
in investigate that raises a plain RuntimeError) never stops the card. The rules-verdict card
still goes out with the existing "failed" agent line, the receipt is written, and the exception
text reaches neither the card nor the model."""
import json

import httpx
import pytest

from release_world import text, tool_use
from pagelog import release
from pagelog.alert import templates
from pagelog.core import gateway, store
from pagelog.core.interfaces import WatchConfig
from pagelog.design import text as T
from pagelog.release import agent

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
SECRET = "poisoned release"


def boom(*a, **k):
    raise RuntimeError(SECRET)


def model_raises(world, monkeypatch):
    world.script = [tool_use("saved_record", {"package": "axios"}, 1), boom]


def tool_raises(world, monkeypatch):
    real = world.handle

    def handle(req):
        if req.url.host == "api.osv.dev":
            raise RuntimeError(SECRET)
        return real(req)
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handle))
    world.script = [tool_use("advisory", {"package": "axios", "version": "1.14.1"}, 1),
                    text("done", 2)]


def investigate_raises(world, monkeypatch):
    monkeypatch.setattr(agent, "_cross_check", boom)
    world.script = [tool_use("saved_record", {"package": "axios"}, 1), text("done", 2)]


CASES = {"model": model_raises, "tool": tool_raises, "investigate": investigate_raises}


@pytest.mark.parametrize("where", CASES)
def test_the_card_goes_out_when_the_agent_run_raises(world, monkeypatch, where):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    CASES[where](world, monkeypatch)
    r = release.dispatch(AXIOS)
    assert len(world.cards) == 1, f"cards: {len(world.cards)}"
    (card,) = world.cards
    assert card["receipt"]["verdict"] == "ALERT" and card["stop"] == "failed" and card["found"] == ""
    if where != "model":   # the model path is the existing status "error" path (stopped_early as it is)
        assert card["receipt"]["package"]["stopped_early"] is True
    line = templates.fix_card(card["receipt"], card["found"], None, card["stop"])
    assert T.AGENT_NONE["failed"] in line
    assert [x["id"] for x in store.list_receipts(10)] == [r["id"]]
    assert SECRET not in line and SECRET not in json.dumps(card["receipt"])
    assert SECRET not in json.dumps([m["body"]["messages"] for m in world.model_requests])


def test_a_failed_tool_is_logged_without_its_text(world, monkeypatch):
    tool_raises(world, monkeypatch)
    release.dispatch(AXIOS)
    calls = world.cards[0]["receipt"]["tool_calls"]
    assert calls[0] == {"tool": "advisory", "args": {"package": "axios", "version": "1.14.1"},
                        "allowed": True, "result": "failed: RuntimeError"}
    assert calls[-1] == {"tool": "cross_check", "result": "match"}
