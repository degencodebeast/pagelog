"""Text rules of the page loop: cleanup, diff, number rule, time zones, injection flags.

Pure functions. The rules follow spec section 6. A change to any
rule here changes the rules version label.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from pagelog.core import clock
from pagelog.core.interfaces import WatchConfig

# ---------- cleanup ----------

_IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://[^\s)>\]]+")
_TRACK = re.compile(r"(?:utm_[a-z_]+|fbclid|gclid|mc_cid|mc_eid|igshid|ref_src)=[^&\s#]*", re.I)
_SKIP = re.compile(r"^skip to (main )?content$", re.I)
_COOKIE = re.compile(r"\b(we|this site|this website) uses? cookies\b|accept (all )?cookies"
                     r"|\bcookies? (policy|settings|preferences|consent|banner)\b", re.I)
_SEPARATOR = re.compile(r"^\|?[\s:|-]*-{3,}[\s:|-]*$")


def _strip_tracking(m: re.Match[str]) -> str:
    url = _TRACK.sub("", m.group(0))
    return re.sub(r"[?&]+$", "", re.sub(r"\?&+", "?", re.sub(r"&{2,}", "&", url)))


def _section(text: str, watch: WatchConfig) -> str:
    """Keep the text from `section_start` up to `section_end`. A start or end that is not
    found leaves the text whole: a moved marker never gives an empty page."""
    if watch.section_start:
        i = text.find(watch.section_start)
        if i >= 0:
            text = text[i:]
    if watch.section_end:
        j = text.find(watch.section_end, len(watch.section_start))
        if j >= 0:
            text = text[:j]
    return text


def clean(text: str, watch: WatchConfig) -> str:
    text = _URL.sub(_strip_tracking, _LINK.sub(r"\1", _IMG.sub("", _section(text, watch))))
    lines = []
    for raw in text.splitlines():
        line = raw.replace("**", "").replace("__", "").replace("`", "")
        line = re.sub(r"^\s*(?:#+\s+|>\s*|[*+-]\s+)", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if not line or _SEPARATOR.match(line) or "©" in line or _SKIP.match(line) or _COOKIE.search(line):
            continue
        lines.append(line)
    return "\n".join(lines)


def diff(old: str, new: str) -> dict[str, list[str]]:
    def lines(t: str) -> list[str]:
        return [x.strip() for x in t.splitlines() if x.strip()]
    removed: list[str] = []
    added: list[str] = []
    for d in difflib.unified_diff(lines(old), lines(new), lineterm="", n=0):
        if d.startswith(("---", "+++", "@@")):
            continue
        (removed if d.startswith("-") else added).append(d[1:])
    return {"removed": removed, "added": added}


# ---------- number rule ----------

_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}
_WORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "hundred": 100, "thousand": 1000})
_WORD = "|".join(sorted(_WORDS, key=len, reverse=True))
_UNIT_WORDS = r"(?:gb|mb|tb|gib|requests?|executions?|seats?|dollars?|euros?|usd|eur|gbp)"
_NUM = r"\d[\d,]*(?:\.\d+)?"
_MONTH = (r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?")
_UNIT_LINE = re.compile(rf"[$€£¥]|%|\bper\b|\b{_UNIT_WORDS}\b", re.I)
_DATE_LINE = re.compile(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b{_MONTH}\s+\d|\d\s+{_MONTH}\b", re.I)
_COUNTER = re.compile(rf"{_NUM}\s*(?:views?|stars?|downloads?)\b", re.I)
_NUMBER_TOKEN = re.compile(rf"\b(?:{_NUM}|(?:{_WORD})(?=[\s-]+{_UNIT_WORDS}\b))", re.I)


# Q-07-5: a count followed by a period. It forces ALERT only with a plan name or a price on the
# same line. Otherwise it does not force; it is not exempt either, so the scorer sees it (Q-07e-6).
_COUNT_PERIOD = re.compile(
    rf"{_NUM}\s*(?:[A-Za-z\u2019'-]+(?:\s+|(?=/))){{0,3}}"
    r"(?:/\s*(?:mo|month|day)|per\s+(?:month|day|mo)|a\s+(?:month|day)|(?:/\s*)?(?:daily|monthly))\b", re.I)
_PLAN_OR_PRICE = re.compile(
    r"[$€£¥]|\b(?:usd|eur|gbp)\b"
    r"|\b(?:free|pro|scale|enterprise|starter|team|business|developer|basic|premium|plans?)\b", re.I)


def _period_counter(line: str) -> bool:
    return (bool(_COUNT_PERIOD.search(line)) and not _PLAN_OR_PRICE.search(line)
            and not _NUMBER_TOKEN.search(_COUNT_PERIOD.sub("", line)))


def _is_counter_line(line: str) -> bool:
    return bool(_COUNTER.search(line)) and not _NUMBER_TOKEN.search(_COUNTER.sub("", line))


def _is_exempt(line: str) -> bool:
    return "©" in line or _is_counter_line(line)


def _unit_lines(lines: list[str]) -> Counter[tuple[str, tuple[float, ...]]]:
    """Whole unit or date lines as (line with numbers masked, its numbers in order). Years on
    "\u00a9" lines and counters followed by "views", "stars" or "downloads" are ignored."""
    found: Counter[tuple[str, tuple[float, ...]]] = Counter()
    for line in lines:
        if "\u00a9" in line or _period_counter(line):
            continue
        if not (_UNIT_LINE.search(line) or _DATE_LINE.search(line)
                or (_COUNT_PERIOD.search(line) and _PLAN_OR_PRICE.search(line))):
            continue
        line = _COUNTER.sub("", line)
        nums = tuple(float(_WORDS[t.lower()]) if t.lower() in _WORDS else float(t.replace(",", ""))
                     for t in _NUMBER_TOKEN.findall(line))
        found[(_NUMBER_TOKEN.sub("#", line), nums)] += 1
    return found


def _number_rule(removed: list[str], added: list[str]) -> bool:
    """Forced when numbers on unit or date lines changed. Identical lines cancel (a reorder is
    no change); a line whose text is the same but whose numbers moved counts, even when the
    numbers only swap between two lines."""
    gone, new = _unit_lines(removed), _unit_lines(added)
    gone, new = gone - new, new - gone
    if Counter(n for (_, ns), c in gone.items() for n in ns for _ in range(c)) != \
            Counter(n for (_, ns), c in new.items() for n in ns for _ in range(c)):
        return True
    masks = {m for m, _ in gone} & {m for m, _ in new}
    return any(Counter({ns: c for (mm, ns), c in gone.items() if mm == m})
               != Counter({ns: c for (mm, ns), c in new.items() if mm == m}) for m in masks)


def classify(removed: list[str], added: list[str]) -> dict[str, Any]:
    """What code alone can say about a diff."""
    changed = removed + added
    return {
        "forced": _number_rule(removed, added),
        "exempt_only": bool(changed) and all(_is_exempt(x) for x in changed),
    }


# ---------- injection flags (G12) ----------

_FLAGS = {"ignore previous": r"ignore\s+(?:all\s+)?previous", "rate this": r"rate\s+this",
          "system prompt": r"system\s+prompt", "instructions": r"instructions"}


def injection_flags(lines: list[str]) -> list[str]:
    """Flags only. A flag never changes the verdict."""
    text = "\n".join(lines)
    return [name for name, pat in _FLAGS.items() if re.search(pat, text, re.I)]


# ---------- time zones (D3) ----------

def _nth_sunday(year: int, month: int, n: int) -> datetime:
    d = datetime(year, month, 1)
    return d + timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))


def _us_offset(year: int, local: datetime, std: int) -> int:
    """US rule: DST from the second Sunday of March 02:00 to the first Sunday of November 02:00."""
    start = _nth_sunday(year, 3, 2).replace(hour=2)
    end = _nth_sunday(year, 11, 1).replace(hour=2)
    return std + 1 if start <= local < end else std


_FIXED = {"PST": -8, "PDT": -7, "EST": -5, "EDT": -4, "UTC": 0, "GMT": 0, "CET": 1, "WAT": 1}
_US_STD = {"PT": -8, "ET": -5}
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_WHEN = [
    re.compile(rf"(?P<d>\d{{1,2}})\s+(?P<mon>{_MONTH})(?:,?\s+(?P<y>\d{{4}}))?,?\s+(?:at\s+)?"
               r"(?P<h>\d{1,2}):(?P<m>\d{2})(?:\s*(?P<ap>[ap]m))?(?:\s+(?P<z>[A-Za-z]{2,5})\b)?", re.I),
    re.compile(rf"(?P<mon>{_MONTH})\s+(?P<d>\d{{1,2}})(?:,?\s+(?P<y>\d{{4}}))?,?\s+(?:at\s+)?"
               r"(?P<h>\d{1,2}):(?P<m>\d{2})(?:\s*(?P<ap>[ap]m))?(?:\s+(?P<z>[A-Za-z]{2,5})\b)?", re.I),
    re.compile(r"(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})[T ](?P<h>\d{2}):(?P<m>\d{2})"
               r"(?:\s*(?P<ap>[ap]m))?(?:\s+(?P<z>[A-Za-z]{2,5})\b)?", re.I),
]


def zone_notes(lines: list[str], user_offset_hours: int = 1, user_label: str = "Lagos") -> list[str]:
    """Convert only dates that state a known zone. Otherwise say so; never guess."""
    notes: list[str] = []
    for line in lines:
        for rx in _WHEN:
            m = rx.search(line)
            if not m:
                continue
            g = m.groupdict()
            zone = g["z"] if g["z"] and g["z"].isupper() else None
            if zone is None:
                notes.append(f"{m.group(0).strip()}: zone not stated")
            elif zone not in _FIXED and zone not in _US_STD:
                notes.append(f"{m.group(0).strip()}: zone not recognised")
            else:
                try:
                    month = int(g["mo"]) if g.get("mo") else _MONTHS[g["mon"][:3].lower()]
                    year = int(g["y"]) if g["y"] else clock.now().year
                    hour = int(g["h"]) % 12 + (12 if (g["ap"] or "").lower() == "pm" else 0) \
                        if g["ap"] else int(g["h"])
                    local = datetime(year, month, int(g["d"]), hour, int(g["m"]))
                except ValueError:
                    notes.append(f"{m.group(0).strip()}: date not valid")
                    break
                off = _FIXED[zone] if zone in _FIXED else _us_offset(year, local, _US_STD[zone])
                there = (local - timedelta(hours=off) + timedelta(hours=user_offset_hours))
                fmt = "%-d %b %H:%M"
                notes.append(f"{local.strftime(fmt)} {zone} = {there.strftime(fmt)} {user_label}")
            break
    return notes
