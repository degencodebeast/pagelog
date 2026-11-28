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


@pytest.mark.parametrize("allowed", [agent.TOOL_CALL_LIMIT])
def test_the_limit_sentence_names_the_limit(monkeypatch, allowed):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    assert f"The agent stopped at its limit of {agent.TOOL_CALL_LIMIT} tool calls." in card(allowed)


@pytest.mark.parametrize("allowed,want", [
    (1, "The agent stopped at its request limit after 1 tool call."),
    (3, "The agent stopped at its request limit after 3 tool calls."),
    (agent.TOOL_CALL_LIMIT - 1, f"The agent stopped at its request limit after {agent.TOOL_CALL_LIMIT - 1} tool calls."),
])
def test_fewer_calls_than_the_limit_say_the_request_limit(monkeypatch, allowed, want):
    """06f TC95: a tool_limit stop with fewer allowed calls (the request-count trigger)
    does not claim the full limit."""
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    got = card(allowed)
    assert want in got
    assert "its limit of" not in got


def test_no_allowed_call_with_a_finding_uses_the_zero_call_sentence(monkeypatch):
    monkeypatch.setattr(templates, "_public_url", lambda: "")
    got = card(0)
    assert "The agent stopped at its limit before any tool call gave a result." in got
    assert "its limit of" not in got and "request limit" not in got
