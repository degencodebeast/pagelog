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
from pagelog.design import text as T
from pagelog.design.text import (ALERT_ORDER, BUTTONS, EMPTY, FIX_CARD, FIX_CARD_ORDER, MESSAGE,
                                 REPLY, UNKNOWN_ORDER, cost_vendor)

MAX_TEXT = 4096  # Telegram's limit for one message
CUT_NOTE = T.CUT_NOTE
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
    vendors: dict[str, list[Any]] = {}   # vendor words -> [unit, usd sum, count], first seen first
    for i in (cost or {}).get("items") or []:
        if isinstance(i.get("usd"), (int, float)):
            name, unit = cost_vendor(i.get("what"))
            v = vendors.setdefault(trim(name, 40), [unit, 0.0, 0])
            v[1], v[2] = v[1] + i["usd"], v[2] + 1
    parts = [f"{name} " + (T.COUNT["one" if n == 1 else "many"].format(usd=usd(x), n=n, unit=unit)
                           if unit else usd(x)) for name, (unit, x, n) in vendors.items()]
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


NO_FIX = "; fix not prepared: "   # release/flow.py writes this into a package UNKNOWN rule


def _no_fix_kind(problem: str) -> str | None:
    """What release/flow.py and release/pin.py write: "refused at <layer>", npm_install's
    "npm ..." errors, and diff_check's package.json and lockfile problems."""
    if problem.startswith("refused at "):
        return "refused"
    if problem.startswith("npm "):
        return "npm"
    if problem.startswith(("package.json ", "lockfile ")) or problem.endswith(" is not in package.json"):
        return "pin_check"
    if problem.startswith("repo has no "):
        return "repo_files"
    if problem in ("no judged clean version to pin", "no earlier version without a suspect flag"):
        return "no_good"
    if problem.startswith("demo_repo is not set"):
        return "no_demo_repo"
    if "GitHub " in problem or "/github/" in problem:   # sources.github and its gateway calls
        return "github"
    if problem.startswith("refusing to pin "):
        return "bad_version"
    return None


NO_FIX_ORDER = ("refused", "npm", "pin_check", "repo_files", "no_good", "no_demo_repo", "github",
                "bad_version")


def _no_fix_tail(problems: str) -> str:
    kinds = {_no_fix_kind(p.strip()) for p in problems.split("; ")}
    return T.NO_FIX_TAILS[next((k for k in NO_FIX_ORDER if k in kinds), None)]


def rule_words(rule: str) -> str:
    """The plain "Why:" words of a page rule; the rule text itself stays in the receipt."""
    head, _, notes = rule.partition("; ")
    for start, words in T.PAGE_RULES.items():
        if head.startswith(start):
            return words + (" " + T.ZONE_NOTE.format(notes=notes) if notes else "")
    return rule


def alert(r: dict[str, Any], prefix: str | None) -> str:
    """ALERT or UNKNOWN for one check receipt. A package receipt with fired rules says them in
    the fix card's plain phrases, never the rule ids; a suspect release gets the card's head."""
    unknown = r["verdict"] == "UNKNOWN"
    pkg = (r.get("package") or {}) if r.get("kind") == "package" else {}
    fired = bool(pkg.get("rules_fired"))
    no_fix = unknown and r.get("kind") == "package" and NO_FIX in (r.get("rule") or "")
    head = "head_no_fix" if no_fix else "head_unknown" if unknown else "head"
    lines = {
        "head": MESSAGE[head].format(verdict=r["verdict"], watch=r["watch"]),
        "rules_fired": why_line(pkg) if fired and no_fix else None,
        # the rule text that held the replay label is not shown, so the card's REPLAY line is
        "replay": FIX_CARD["replay"] if fired and r.get("replay") else None,
        "page": MESSAGE["page"].format(page=trim(r["page"], 300)) if r.get("page") else None,
        "hash": hash_line(prefix),
        "cost": cost_line(r.get("cost")),
        "recheck": recheck_line(r.get("id"), _public_url()),
    }
    rule = r.get("rule") or EMPTY["rule"]
    if no_fix and fired:   # the rule ids are on the line above in plain words
        rule = _no_fix_tail(rule[rule.index(NO_FIX) + len(NO_FIX):])
    rule = trim(rule, 500)
    if not unknown and fired and pkg.get("bad"):
        lines["head"] = FIX_CARD["suspect"].format(name=trim(pkg.get("name"), 100),
                                                   bad=trim(pkg.get("bad"), 50))
    if unknown:
        lines["reason"] = MESSAGE["reason"].format(reason=rule)
    elif fired:
        lines["rule"] = why_line(pkg)
    else:
        lines["changed"] = change_line(r.get("diff"))
        lines["rule"] = MESSAGE["rule"].format(rule=rule_words(rule))
    return _lay_out(UNKNOWN_ORDER if unknown else ALERT_ORDER, lines)


def _base_line(pkg: dict[str, Any]) -> str | None:
    """The release-rule base line, as 13f put it in `package.base_line` (Q-08d-1)."""
    line = pkg.get("base_line")
    return trim(line, 300) if isinstance(line, str) and line else None


# Record text reaches the evidence, so only an npm-shaped name and version go on the card.
_DEP = r"((?:@[A-Za-z0-9][\w.~-]*/)?[A-Za-z0-9][\w.~-]*)@([\w.^~<>=*+-]+)"
_NEW_DEP = re.compile(rf"{_DEP} is new since \S+")
_CARRIED_DEP = re.compile(rf"still carries \S+ first added in \S+ \({_DEP}, not in \S+\)")
DEPS_SHOWN = 3   # the "why" sentence names this many dependencies, then "and K more"


def _deps(evidence: list[Any]) -> str:
    deps = []
    for e in evidence:
        m = _NEW_DEP.fullmatch(str(e)) or _CARRIED_DEP.fullmatch(str(e))
        if m:
            deps.append(f"{trim(m.group(1), 100)} {trim(m.group(2), 50)}")
    if not deps:
        return T.DEPENDENCY["none"]
    if len(deps) == 1:
        return T.DEPENDENCY["one"].format(dep=deps[0])
    extra = len(deps) - DEPS_SHOWN
    shown = ", ".join(deps[:DEPS_SHOWN]) + (f" and {extra} more" if extra > 0 else "")
    return T.DEPENDENCY["many"].format(n=len(deps), deps=shown)


def why_line(pkg: dict[str, Any]) -> str:
    """One sentence from the fired rule ids: one plain phrase per id, a repeated verb dropped."""
    ids = pkg.get("rules_fired") or []
    if not ids:
        return FIX_CARD["rules_fired"].format(rules=EMPTY["rules_fired"])
    phrases, verb = [], None
    for rule in ids:
        words = T.RULE_PHRASES.get(rule)
        if words is None:
            phrases.append(trim(rule, 60))
            verb = None
            continue
        words = words.format(deps=_deps(pkg.get("evidence") or []))
        first, _, rest = words.partition(" ")
        phrases.append(rest if first == verb else words)
        verb = first
    rules = phrases[0] if len(phrases) == 1 else ", ".join(phrases[:-1]) + ", and " + phrases[-1]
    return FIX_CARD["rules_fired"].format(rules=trim(rules, 400))


_LOCK_PINS = re.compile(r"lockfile pins (\S+)(?: \(the suspect version\))?")
_LOCK_ALSO = re.compile(r"lockfile also holds (\S+) \(the suspect version\) under another package")
_LOCK_HOLDS = re.compile(r"lockfile holds (.+) under other packages")
_RANGE = re.compile(r"(range allows|range does not allow) (\S+)")


def _exposure_part(part: str, good: Any) -> str | None:
    e = T.EXPOSURE
    m = _RANGE.fullmatch(part)
    if m:
        return e[m.group(1)].format(v=m.group(2))
    m = _LOCK_PINS.fullmatch(part)
    if m:
        key = ("lockfile pins bad" if part.endswith("(the suspect version)") else
               "lockfile pins good" if m.group(1) == good else "lockfile pins")
        return e[key].format(v=m.group(1))
    m = _LOCK_ALSO.fullmatch(part)
    if m:
        return e["lockfile also holds"].format(v=m.group(1))
    m = _LOCK_HOLDS.fullmatch(part)
    if m:
        return e["lockfile holds"].format(v=m.group(1).replace(" (the suspect version)", ""))
    return e[part] if part in e else None


def exposure_line(pkg: dict[str, Any]) -> str:
    """Plain sentences from `package.exposure`; words it does not know show as they are."""
    raw = pkg.get("exposure") or EMPTY["exposure"]
    out = [_exposure_part(p.strip(), pkg.get("good")) for p in str(raw).split(";")]
    return trim(" ".join(out) if None not in out else raw, 300)


def _tool_calls(r: dict[str, Any]) -> int:
    return sum(1 for c in r.get("tool_calls") or [] if isinstance(c, dict) and c.get("allowed"))


REFUSED_LAYERS_SHOWN = 5   # the Refused line names this many layers, then "and K more"


def _layer_list(layers: list[str]) -> str:
    shown = ", ".join(trim(x, 60) for x in layers[:REFUSED_LAYERS_SHOWN])
    extra = len(layers) - REFUSED_LAYERS_SHOWN
    return f"{shown} and {extra} more" if extra > 0 else shown


def _calls(n: int) -> str:
    return T.TOOL_CALLS["one" if n == 1 else "many"].format(n=n)


def _agent_lines(found: str, stop: str | None, n: int) -> tuple[str, str | None]:
    """The agent line and the stop line. With no finding the agent line says why the run
    stopped; with a finding a stop line follows when a limit stopped it."""
    f = FIX_CARD
    calls = _calls(n)
    if not found:
        key = ("tool_limit_none" if stop == "tool_limit" else "none_none" if stop is None
               else stop) if n == 0 else stop
        return T.AGENT_NONE.get(key, T.AGENT_NONE[None]).format(calls=calls), None
    stopped = {"tool_limit": f["stopped_tool_limit"], "cost_cap": f["stopped_early"]}.get(stop)
    if stop == "tool_limit":
        limit = I.release_tool_call_limit()
        if n == 0:   # 06f: no call ran, so neither limit sentence is true
            stopped = T.AGENT_NONE["tool_limit_none"]
        elif n < limit:   # 06f: the request-count trigger stopped it before the call limit
            stopped = f["stopped_request_limit"]
        else:   # 13l: the limit sentence names the limit, not the count of calls
            calls = _calls(limit)
    return f["agent_found"].format(found=trim(found, 300)), stopped and stopped.format(calls=calls)


def fix_card(r: dict[str, Any], found: str, prefix: str | None, stop: str | None = None) -> str:
    """`stop`: the reason the agent run stopped (agent.investigate's "stop"), or None."""
    pkg = r.get("package") or {}
    refusals = r.get("refusals") or []
    layers = sorted({x.get("layer") for x in refusals if x.get("layer")})
    name = trim(pkg.get("name"), 100)
    f = FIX_CARD
    agent_line, stop_line = _agent_lines(found, stop, _tool_calls(r))
    lines = {
        "replay": f["replay"] if r.get("replay") else None,
        "suspect": f["suspect"].format(name=name, bad=trim(pkg.get("bad"), 50)),
        "rules_fired": why_line(pkg),
        "agent_found": agent_line,
        "stopped_early": stop_line,
        "your_repo": f["your_repo"].format(exposure=exposure_line(pkg)),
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
    lines = [T.SUMMARY_HEAD.format(day=day, n=len(reviews))]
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
