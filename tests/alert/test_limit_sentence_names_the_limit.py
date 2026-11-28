"""13l (Q-06e-11 A): "The agent stopped at its limit of N tool calls" names the tool limit,
not the count of calls the run made."""
import pytest

from pagelog.alert import templates
from pagelog.release import agent


def card(allowed: int) -> str:
    r = {"id": "axios/1", "verdict": "ALERT", "refusals": [],
         "tool_calls": [{"allowed": True}] * allowed,
         "package": {"name": "axios", "good": "1.14.0", "bad": "1.14.1",
                     "rules_fired": ["new_dependency"], "stopped_early": True}}
    return templates.fix_card(r, "a finding", None, "tool_limit")


@pytest.mark.parametrize("allowed", [1, 3, agent.TOOL_CALL_LIMIT])
def test_the_limit_sentence_names_the_limit(monkeypatch, allowed):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    assert f"The agent stopped at its limit of {agent.TOOL_CALL_LIMIT} tool calls." in card(allowed)
