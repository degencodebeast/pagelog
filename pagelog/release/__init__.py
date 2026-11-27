"""The release flow: the functions `core.interfaces` forwards to (`release_*`)."""
from __future__ import annotations

from typing import Any

from pagelog.release.agent import investigate
from pagelog.release.flow import dispatch, npm_record
from pagelog.release.pr import open_pr
from pagelog.release.rules import suspect


def outcome(record: bytes, tags: list[str],
            last: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the rules decide for one check (Q-13d-11): the re-check compares it with the
    receipt."""
    from pagelog.release import rules
    o = rules.outcome(rules.load(record), tags, last)
    return {"verdict": o["verdict"], "bad": o["bad"], "good": o["good"]}


def prepare_pin(package: str, good: str, added: list[str] | None = None) -> dict[str, Any]:
    """TC2 pin plan on the demo repo. `added`: dependencies the suspect release added."""
    from pagelog.release import pin
    return pin.prepare(package, good, added)


__all__ = ["dispatch", "investigate", "npm_record", "open_pr", "outcome", "prepare_pin",
           "suspect"]
