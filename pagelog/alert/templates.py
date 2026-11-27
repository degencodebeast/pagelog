"""Telegram message text (G14). Plain text, one item per line, built from receipt fields only.

This is the interim template text; the final copy replaces the strings in this file.
"""
from __future__ import annotations

import re
from typing import Any

_LIST_PREFIX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_MAX_SIDE = 200


def trim(line: str) -> str:
    """One diff line for a message: no markdown list prefix, no extra spaces, length capped."""
    s = " ".join(_LIST_PREFIX.sub("", line).split())
    return s if len(s) <= _MAX_SIDE else s[:_MAX_SIDE - 3] + "..."


def usd(x: float) -> str:
    s = f"{x:.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(4, '0')}"


def cost_line(cost: dict[str, Any] | None) -> str:
    total = (cost or {}).get("total")
    if total is None:
        return "Cost: unknown"
    parts = [f"{i.get('what', 'item')} {usd(i['usd'])}" for i in (cost or {}).get("items") or []
             if isinstance(i.get("usd"), (int, float))]
    return f"Cost: USD {usd(total)}" + (f" ({', '.join(parts)})" if parts else "")


def change_line(diff: dict[str, Any] | None) -> str | None:
    removed = [trim(x) for x in (diff or {}).get("removed") or [] if x.strip()]
    added = [trim(x) for x in (diff or {}).get("added") or [] if x.strip()]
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
    lines = [f"{r['verdict']}: {r['watch']}"]
    if r.get("page"):
        lines.append(f"Page: {r['page']}")
    if r["verdict"] == "UNKNOWN":
        lines.append(f"Reason: {r.get('rule') or 'not stated'}")
    else:
        change = change_line(r.get("diff"))
        if change:
            lines.append(change)
        lines.append(f"Rule: {r.get('rule') or 'not stated'}")
    lines += [hash_line(prefix), cost_line(r.get("cost")), recheck_line(r.get("id"))]
    return "\n".join(lines)


def fix_card(r: dict[str, Any], found: str, prefix: str | None) -> str:
    pkg = r.get("package") or {}
    refusals = r.get("refusals") or []
    layers = sorted({x.get("layer") for x in refusals if x.get("layer")})
    lines = ["Replay of a saved record"] if r.get("replay") else []
    lines += [
        f"Suspect release: {pkg.get('name')} {pkg.get('bad')}",
        f"Rules fired: {', '.join(pkg.get('rules_fired') or []) or 'none'}",
        f"Agent found: {found or 'nothing'}",
    ]
    if pkg.get("stopped_early"):
        lines.append("Agent stopped early at its cost cap; findings so far are above")
    lines += [
        f"Your repo: {pkg.get('exposure') or 'not checked'}",
        f"Fix: pin {pkg.get('name')} to {pkg.get('good')} (last good version)",
        f"Refused calls: {len(refusals)}" + (f" ({', '.join(layers)})" if layers else ""),
        hash_line(prefix), cost_line(r.get("cost")), recheck_line(r.get("id")),
    ]
    return "\n".join(lines)


APPROVE = "Approve"
DECLINE = "Decline"


def confirm_pr(pr_url: str) -> str:
    return f"Pin PR opened: {pr_url}"


def summary(day: str, reviews: list[dict[str, Any]], not_sent: list[dict[str, Any]]) -> str:
    """`reviews`: REVIEW receipts (or ledger lines when the receipt is not in the cache).
    `not_sent`: ledger lines of alerts that did not go out."""
    lines = [f"Daily summary {day}: {len(reviews)} REVIEW"]
    for r in reviews:
        lines += ["", f"REVIEW: {r.get('watch') or r.get('id')}"]
        change = change_line(r.get("diff"))
        if change:
            lines.append(change)
        lines.append(recheck_line(r.get("id")))
    if not_sent:
        lines += ["", f"Alerts not sent: {len(not_sent)}"]
        lines += [f"Not sent: {x.get('receipt_id')} ({x.get('verdict')})" for x in not_sent]
    return "\n".join(lines)
