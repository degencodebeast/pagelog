"""Append-only ledger (one JSON line per event) and the spend caps.

A lock file next to ledger.jsonl serialises every append and every reserve.
Days are Africa/Lagos dates. A reservation counts at its held amount until `settle`
replaces it with the real cost; failed checks therefore count.
"""
import contextlib
import fcntl
import json
import uuid
from datetime import timedelta
from typing import Any, Iterator

from pagelog.core import clock, home
from pagelog.core.interfaces import BudgetExhausted, Config, Reservation

DAY_CAP_USD = 0.10
MONTH_CAP_USD = 3.00


def _path():
    return home() / "ledger.jsonl"


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    home().mkdir(parents=True, exist_ok=True)
    with open(home() / "ledger.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _append_unlocked(event: dict[str, Any]) -> dict[str, Any]:
    t = clock.now()
    line = {"utc": t.isoformat(timespec="seconds"), "day": clock.lagos_day(t), **event}
    with open(_path(), "a") as fh:
        fh.write(json.dumps(line, sort_keys=True) + "\n")
    return line


def _lines() -> list[dict[str, Any]]:
    p = _path()
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def append(event: dict[str, Any]) -> dict[str, Any]:
    with _locked():
        return _append_unlocked(event)


def read(day: str) -> list[dict[str, Any]]:
    return [e for e in _lines() if e.get("day") == day]


def _spent(lines: list[dict[str, Any]], prefix: str) -> float:
    """Sum held or settled amounts for days that start with `prefix` (`YYYY-MM-DD` or `YYYY-MM`)."""
    held: dict[str, tuple[str, float]] = {}
    for e in lines:
        if e.get("event") == "reserve":
            held[e["reservation"]] = (e["day"], e["amount_usd"])
    for e in lines:
        if e.get("event") == "settle" and e["reservation"] in held:
            held[e["reservation"]] = (held[e["reservation"]][0], e["actual_usd"])
    return sum(a for d, a in held.values() if d.startswith(prefix))


def _caps() -> tuple[float, float]:
    from pagelog.core.interfaces import config_load
    try:
        cfg: Config = config_load()
    except (NotImplementedError, FileNotFoundError):  # no config yet: defaults
        return DAY_CAP_USD, MONTH_CAP_USD
    return cfg.day_cap_usd, cfg.month_cap_usd


def _check_amount(amount: float) -> None:
    if not amount >= 0:  # also rejects NaN
        raise ValueError(f"amount must be 0 or more, got {amount}")


def reserve(amount_usd: float, what: str) -> Reservation:
    _check_amount(amount_usd)
    day_cap, month_cap = _caps()
    with _locked():
        lines = _lines()
        today = clock.lagos_day()
        tomorrow = (clock.now().astimezone(clock.LAGOS) + timedelta(days=1)).strftime("%Y-%m-%d")
        if _spent(lines, today[:7]) + amount_usd > month_cap + 1e-9:  # month stop wins
            y, m = int(today[:4]), int(today[5:7])
            raise BudgetExhausted(f"{y + m // 12}-{m % 12 + 1:02d}-01")
        if _spent(lines, today) + amount_usd > day_cap + 1e-9:
            raise BudgetExhausted(tomorrow)
        res = Reservation(uuid.uuid4().hex[:12], amount_usd, what)
        _append_unlocked({"event": "reserve", "reservation": res.id,
                          "amount_usd": amount_usd, "what": what})
        return res


def settle(reservation: Reservation, actual_usd: float | None) -> None:
    if actual_usd is not None:
        _check_amount(actual_usd)
    amount = reservation.amount_usd if actual_usd is None else actual_usd
    append({"event": "settle", "reservation": reservation.id, "actual_usd": amount})
