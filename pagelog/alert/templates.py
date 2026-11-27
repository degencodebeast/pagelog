"""Telegram message text (G14). Plain text, one item per line, built from receipt fields only.

This is the interim template text; the final copy replaces the strings in this file.
Free text (page text, rules, agent output) is always one line with a length cap, so it cannot
add a line of its own. `fit` cuts free lines first; the fixed Hash, Cost and Re-check lines
are never cut.
"""
from __future__ import annotations

import re
from typing import Any

MAX_TEXT = 4096  # Telegram's limit for one message
CUT_NOTE = "(cut; the full record is in the ledger)"
_LIST_PREFIX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def trim(text: Any, cap: int = 200) -> str:
    """Free text for a message: one line, no markdown list prefix, no extra spaces, capped."""
    s = " ".join(_LIST_PREFIX.sub("", str(text)).split())
    return s if len(s) <= cap else s[:cap - 3] + "..."


def fit(head: list[str], tail: list[str]) -> str:
    """Join the lines. Over MAX_TEXT: cut the free `head` lines, keep the fixed `tail` lines."""
    text = "\n".join(head + tail)
    if len(text) <= MAX_TEXT:
        return text
    room = MAX_TEXT - len("\n".join(tail)) - len(CUT_NOTE) - 2
    return "\n".join([("\n".join(head))[:max(room, 0)].rstrip(), CUT_NOTE] + tail)


def usd(x: float) -> str:
    s = f"{x:.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(4, '0')}"


def cost_line(cost: dict[str, Any] | None) -> str:
    total = (cost or {}).get("total")
    if total is None:
        return "Cost: unknown"
    parts = [f"{trim(i.get('what', 'item'), 40)} {usd(i['usd'])}"
             for i in (cost or {}).get("items") or [] if isinstance(i.get("usd"), (int, float))]
    return f"Cost: USD {usd(total)}" + (f" ({', '.join(parts)})" if parts else "")


def change_line(diff: dict[str, Any] | None) -> str | None:
    removed = [trim(x) for x in (diff or {}).get("removed") or [] if str(x).strip()]
    added = [trim(x) for x in (diff or {}).get("added") or [] if str(x).strip()]
    if not removed and not added:
        return None
    more = max(len(removed), len(added)) - 1
    tail = f" (+{more} more line{'s' if more > 1 else ''})" if more > 0 else ""
    if removed and added:
        return f"Changed: {removed[0]} to {added[0]}{tail}"
    return f"{'Removed' if removed else 'Added'}: {(removed or added)[0]}{tail}"


def hash_line(prefix: str | None) -> str:
    return f"Hash: {prefix} (first 16 hex of the copy's SHA-256)" if prefix else "Hash: no copy"


def recheck_line(receipt_id: str | None) -> str:
    return f"Re-check: /verify/{receipt_id}"


def alert(r: dict[str, Any], prefix: str | None) -> str:
    """ALERT or UNKNOWN for one check receipt."""
    head = [f"{r['verdict']}: {r['watch']}"]
    if r.get("page"):
        head.append(f"Page: {trim(r['page'], 300)}")
    if r["verdict"] == "UNKNOWN":
        head.append(f"Reason: {trim(r.get('rule') or 'not stated', 500)}")
    else:
        change = change_line(r.get("diff"))
        if change:
            head.append(change)
        head.append(f"Rule: {trim(r.get('rule') or 'not stated', 500)}")
    return fit(head, [hash_line(prefix), cost_line(r.get("cost")), recheck_line(r.get("id"))])


def fix_card(r: dict[str, Any], found: str, prefix: str | None) -> str:
    pkg = r.get("package") or {}
    refusals = r.get("refusals") or []
    layers = sorted({x.get("layer") for x in refusals if x.get("layer")})
    head = ["Replay of a saved record"] if r.get("replay") else []
    head += [
        f"Suspect release: {trim(pkg.get('name'), 100)} {trim(pkg.get('bad'), 50)}",
        f"Rules fired: {trim(', '.join(pkg.get('rules_fired') or []) or 'none', 300)}",
        f"Agent found: {trim(found or 'nothing', 300)}",
    ]
    if pkg.get("stopped_early"):
        head.append("Agent stopped early at its cost cap; findings so far are above")
    head += [
        f"Your repo: {trim(pkg.get('exposure') or 'not checked', 200)}",
        f"Fix: pin {trim(pkg.get('name'), 100)} to {trim(pkg.get('good'), 50)} (last good version)",
        f"Refused calls: {len(refusals)}" + (f" ({', '.join(layers)})" if layers else ""),
    ]
    return fit(head, [hash_line(prefix), cost_line(r.get("cost")), recheck_line(r.get("id"))])


APPROVE = "Approve"
DECLINE = "Decline"


def confirm_pr(pr_url: str) -> str:
    return f"Pin PR opened: {trim(pr_url, 300)}"


_WHAT = {"confirm_pr": "PR confirmation", "summary": "daily summary"}


def not_sent_row(x: dict[str, Any]) -> str:
    what = x.get("what")
    if what == "alert":
        return f"Not sent: {x.get('verdict')} alert for {x.get('receipt_id')}"
    if what == "fix_card":
        return f"Not sent: fix card {x.get('card_id')} for {x.get('receipt_id')}"
    return f"Not sent: {_WHAT.get(what, trim(what, 40))}"


def summary(day: str, reviews: list[dict[str, Any]], not_sent: list[dict[str, Any]],
            failed: int = 0) -> str:
    """`reviews`: REVIEW receipts (or ledger lines when the receipt is not in the cache).
    `not_sent`: ledger lines of messages that did not go out.
    `failed`: the day's `check_failed` count; the line shows only when it is above 0."""
    lines = [f"Daily summary {day} (19:00 to 19:00 Lagos): {len(reviews)} REVIEW"]
    if failed:
        lines.append(f"checks failed: {failed}")
    for r in reviews:
        lines += ["", f"REVIEW: {r.get('watch') or r.get('id')}"]
        change = change_line(r.get("diff"))
        if change:
            lines.append(change)
        lines.append(recheck_line(r.get("id")))
    if not_sent:
        lines += ["", f"Messages not sent: {len(not_sent)}"]
        lines += [not_sent_row(x) for x in not_sent]
    return fit(lines, [])
