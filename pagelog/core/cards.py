"""Fix cards: one JSON file per card under <home>/cards/.

States: pending -> approved | declined | done; approved -> done | pending (reopen).
`declined` and `done` are final. Every write holds a file lock.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Literal

from pagelog.core import home
from pagelog.core.interfaces import Card

MAX_AGE = timedelta(hours=24)
_ID = re.compile(r"[0-9a-f]{16}")
_NEXT = {
    "pending": {"approved", "declined", "done"},
    "approved": {"done"},
    "declined": set(),
    "done": set(),
}


def _now() -> datetime:
    from pagelog.core.interfaces import clock_now
    try:
        return clock_now()
    except NotImplementedError:
        return datetime.now(timezone.utc)


def _stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def _path(card_id: str):
    if not _ID.fullmatch(card_id):
        raise KeyError(card_id)
    return home() / "cards" / f"{card_id}.json"


def _read(card_id: str) -> Card:
    try:
        return Card(**json.loads(_path(card_id).read_text()))
    except (OSError, ValueError, TypeError):
        raise KeyError(card_id) from None


def _write(card: Card) -> None:
    path = _path(card.id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(card), sort_keys=True))
    os.replace(tmp, path)


@contextmanager
def _lock(card_id: str) -> Iterator[None]:
    path = _path(card_id).with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def get(card_id: str) -> Card:
    """Raises KeyError for an unknown or malformed id."""
    return _read(card_id)


def create(receipt_id: str, plan: dict[str, Any]) -> Card:
    card = Card(id=secrets.token_hex(8), state="pending", receipt_id=receipt_id,
                plan=plan, created_utc=_stamp(_now()))
    with _lock(card.id):
        _write(card)
    return card


def decide(card_id: str, decision: Literal["approved", "declined", "done"]) -> Card:
    """One locked write. ValueError (nothing written) for a repeat, a move the state
    machine forbids, or a pending card older than 24 hours."""
    _read(card_id)  # unknown card: KeyError, no lock file
    with _lock(card_id):
        card = _read(card_id)
        if decision not in _NEXT[card.state]:
            raise ValueError(f"card is {card.state}; cannot become {decision}")
        now = _now()
        if card.state == "pending" and now - datetime.fromisoformat(card.created_utc) > MAX_AGE:
            raise ValueError("card is older than 24 hours")
        card = Card(**{**asdict(card), "state": decision, "decided_utc": _stamp(now)})
        _write(card)
        return card


def reopen(card_id: str, reason: Literal["missed", "failed to start", "job failed"]) -> Card:
    """Under the lock of `decide`: an approved card goes back to pending. ValueError (nothing
    written) for a bad reason, any other state, or a card older than 24 hours. The reason is
    checked, not stored: a card has no field for it."""
    if reason not in ("missed", "failed to start", "job failed"):
        raise ValueError(f"bad reason: {reason!r}")
    _read(card_id)  # unknown card: KeyError, no lock file
    with _lock(card_id):
        card = _read(card_id)
        if card.state != "approved":
            raise ValueError(f"card is {card.state}; only an approved card can reopen")
        if _now() - datetime.fromisoformat(card.created_utc) > MAX_AGE:
            raise ValueError("card is older than 24 hours")
        card = Card(**{**asdict(card), "state": "pending", "decided_utc": None})
        _write(card)
        return card
