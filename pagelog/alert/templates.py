"""Telegram message text. Plain text, one item per line, built from receipt fields only.

The words and the line order come from `pagelog.design.text` (the final text, ticket 08b);
the daily summary keeps its own words, as the design has none (Q-06-7).
Free text (page text, rules, agent output) is always one line with a length cap, so it cannot
add a line of its own. `fit` cuts free lines first; the fixed Hash, Cost and Re-check lines
are never cut.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from pagelog.core import interfaces as I
from pagelog.design.text import (ALERT_ORDER, BUTTONS, EMPTY, FIX_CARD, FIX_CARD_ORDER, MESSAGE,
                                 REPLY, UNKNOWN_ORDER, cost_name)

MAX_TEXT = 4096  # Telegram's limit for one message
CUT_NOTE = "(cut; the full record is in the ledger)"
NOT_SENT_ROW_CHARS = 150  # one "Not sent:" row is cut to this length
NOT_SENT_ROWS = 20  # "Not sent:" rows in the summary; the count line keeps the full number
_LIST_PREFIX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
FIXED = ("hash", "cost", "recheck")  # never cut by `fit`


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
        return MESSAGE["cost_unknown"]
    parts = [f"{trim(cost_name(i.get('what')), 40)} {usd(i['usd'])}"
             for i in (cost or {}).get("items") or [] if isinstance(i.get("usd"), (int, float))]
    if not parts:
        return MESSAGE["cost"].format(total=usd(total))
    return MESSAGE["cost_items"].format(total=usd(total), items=", ".join(parts))


def change_line(diff: dict[str, Any] | None) -> str | None:
    removed = [trim(x) for x in (diff or {}).get("removed") or [] if str(x).strip()]
    added = [trim(x) for x in (diff or {}).get("added") or [] if str(x).strip()]
    if not removed and not added:
        return None
    n = max(len(removed), len(added)) - 1
    more = MESSAGE["more"].format(n=n, lines="lines" if n > 1 else "line") if n > 0 else ""
    if removed and added:
        return MESSAGE["changed"].format(removed=removed[0], added=added[0], more=more)
    return MESSAGE["removed" if removed else "added"].format(line=(removed or added)[0], more=more)


def hash_line(prefix: str | None) -> str:
    return MESSAGE["hash"].format(prefix=prefix) if prefix else MESSAGE["no_hash"]


def recheck_line(receipt_id: str | None, public_url: str) -> str:
    return MESSAGE["recheck"].format(public_url=public_url, receipt_id=receipt_id)


def _public_url() -> str:
    """Read once per message from the loaded config (Q-08b-3)."""
    return I.config_load().public_url


def _lay_out(order: tuple[str, ...], lines: dict[str, str | None]) -> str:
    """Lines in the design's order; a key with no value shows no line."""
    shown = [k for k in order if lines.get(k)]
    return fit([lines[k] for k in shown if k not in FIXED], [lines[k] for k in shown if k in FIXED])


def alert(r: dict[str, Any], prefix: str | None) -> str:
    """ALERT or UNKNOWN for one check receipt."""
    unknown = r["verdict"] == "UNKNOWN"
    lines = {
        "head": MESSAGE["head"].format(verdict=r["verdict"], watch=r["watch"]),
        "page": MESSAGE["page"].format(page=trim(r["page"], 300)) if r.get("page") else None,
        "hash": hash_line(prefix),
        "cost": cost_line(r.get("cost")),
        "recheck": recheck_line(r.get("id"), _public_url()),
    }
    rule = trim(r.get("rule") or EMPTY["rule"], 500)
    if unknown:
        lines["reason"] = MESSAGE["reason"].format(reason=rule)
    else:
        lines["changed"] = change_line(r.get("diff"))
        lines["rule"] = MESSAGE["rule"].format(rule=rule)
    return _lay_out(UNKNOWN_ORDER if unknown else ALERT_ORDER, lines)


def _base_line(pkg: dict[str, Any]) -> str | None:
    """The release-rule base line, as 13f put it in `package.base_line` (Q-08d-1)."""
    line = pkg.get("base_line")
    return trim(line, 300) if isinstance(line, str) and line else None


REFUSED_LAYERS_SHOWN = 5   # the Refused line names this many layers, then "and K more"


def _layer_list(layers: list[str]) -> str:
    shown = ", ".join(trim(x, 60) for x in layers[:REFUSED_LAYERS_SHOWN])
    extra = len(layers) - REFUSED_LAYERS_SHOWN
    return f"{shown} and {extra} more" if extra > 0 else shown


def fix_card(r: dict[str, Any], found: str, prefix: str | None) -> str:
    pkg = r.get("package") or {}
    refusals = r.get("refusals") or []
    layers = sorted({x.get("layer") for x in refusals if x.get("layer")})
    name = trim(pkg.get("name"), 100)
    f = FIX_CARD
    lines = {
        "replay": f["replay"] if r.get("replay") else None,
        "suspect": f["suspect"].format(name=name, bad=trim(pkg.get("bad"), 50)),
        "rules_fired": f["rules_fired"].format(
            rules=trim(", ".join(pkg.get("rules_fired") or []) or EMPTY["rules_fired"], 300)),
        "agent_found": f["agent_found"].format(found=trim(found or EMPTY["found"], 300)),
        "stopped_early": f["stopped_early"] if pkg.get("stopped_early") else None,
        "your_repo": f["your_repo"].format(
            exposure=trim(pkg.get("exposure") or EMPTY["exposure"], 200)),
        "fix": f["fix"].format(name=name, good=trim(pkg.get("good"), 50)),
        "base": _base_line(pkg),
        "refused": (f["refused_layers"].format(count=len(refusals), layers=_layer_list(layers))
                    if layers else f["refused"].format(count=len(refusals))),
        "hash": hash_line(prefix),
        "cost": cost_line(r.get("cost")),
        "recheck": recheck_line(r.get("id"), _public_url()),
    }
    i = FIX_CARD_ORDER.index("fix") + 1
    return _lay_out(FIX_CARD_ORDER[:i] + ("base",) + FIX_CARD_ORDER[i:], lines)


APPROVE = BUTTONS["approve"]
DECLINE = BUTTONS["decline"]


def confirm_pr(pr_url: str) -> str:
    return REPLY["approved"].format(pr_url=trim(pr_url, 300))


_WHAT = {"confirm_pr": "PR confirmation", "summary": "daily summary"}


def not_sent_row(x: dict[str, Any]) -> str:
    what = x.get("what")
    if what == "alert":
        return f"Not sent: {x.get('verdict')} alert for {x.get('receipt_id')}"
    if what == "fix_card":
        return f"Not sent: fix card {x.get('card_id')} for {x.get('receipt_id')}"
    return f"Not sent: {_WHAT.get(what, trim(what, 40))}"


def summary(day: str, reviews: list[dict[str, Any]], not_sent: list[dict[str, Any]],
            failed: int = 0, missed: int = 0, skipped: int = 0,
            earlier: Sequence[dict[str, Any]] = ()) -> str:
    """`reviews`: REVIEW receipts (or ledger lines when the receipt is not in the cache).
    `not_sent`: ledger lines of messages that did not go out.
    `failed`: the day's `check_failed` count; the line shows only when it is above 0.
    `missed`, `skipped`: missed slots and checks skipped at the budget cap (Q17); each count
    line follows the REVIEW list and shows only when it is above 0; `earlier`: dicts with a
    "day" key for earlier summaries that were not sent, one line each after the counts (not
    counted, no trigger). `not_sent` rows (at most NOT_SENT_ROWS, then "and N more") go under
    "Alerts not sent: N". The count lines are the fixed tail: a long REVIEW list is cut first."""
    base = _public_url()
    lines = [f"Daily summary {day} (19:00 to 19:00 Lagos): {len(reviews)} REVIEW"]
    if failed:
        lines.append(f"Checks failed: {failed}")
    for r in reviews:
        lines += ["", f"REVIEW: {r.get('watch') or r.get('id')}"]
        change = change_line(r.get("diff"))
        if change:
            lines.append(change)
        lines.append(recheck_line(r.get("id"), base))
    tail: list[str] = []
    if not_sent:
        tail += ["", f"Alerts not sent: {len(not_sent)}"]
        tail += [trim(not_sent_row(x), NOT_SENT_ROW_CHARS) for x in not_sent[:NOT_SENT_ROWS]]
        if len(not_sent) > NOT_SENT_ROWS:
            tail.append(f"and {len(not_sent) - NOT_SENT_ROWS} more")
    if missed:
        tail += ["", f"Missed checks: {missed}"]
    if skipped:
        tail += ["", f"Checks skipped at the budget cap: {skipped}"]
    if earlier:
        tail.append("")
        tail += [f"Earlier summary not sent: {x.get('day')}" for x in earlier]
    return fit(lines, tail)
