from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pagelog.core import interfaces as I
from pagelog.core import receipt as R
from pagelog.core.interfaces import Receipt, WatchConfig

_SEP = "-->\n\n"
NEEDS_PREVIOUS = "needs the previous copy"
MAX_DOWNLOAD = 5_000_000  # bytes, for each download


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _split(data: bytes) -> tuple[str, str]:
    """(body_sha256 named in the copy header, body)."""
    head, _, body = data.decode("utf-8", errors="replace").partition(_SEP)
    m = re.search(r"^body_sha256: ([0-9a-f]{64})$", head, re.M)
    return (m.group(1) if m else ""), body


def _section(copy: bytes) -> dict[str, str]:
    """The optional `section_start` and `section_end` header lines (JSON strings)."""
    head = copy.decode("utf-8", errors="replace").partition(_SEP)[0]
    found = {}
    for key in ("section_start", "section_end"):
        m = re.search(rf"^{key}: (.*)$", head, re.M)
        if m:
            found[key] = json.loads(m.group(1))
    return found


def _out(result: str, reason: str, rcpt: Receipt, **extra: Any) -> dict[str, Any]:
    return {"result": result, "reason": reason, "receipt_id": rcpt.get("id"),
            "stamp": rcpt.get("stamp"), "recorded_verdict": rcpt.get("verdict"),
            "recorded_alert": _recorded_alert(rcpt), **extra}


def _recorded_alert(rcpt: Receipt) -> dict[str, Any] | None:
    """Receipt data only. Nothing here is checked against Telegram."""
    a = rcpt.get("alert")
    if not a:
        return None
    return {"message_id": a.get("message_id"), "date": a.get("date"), "prefix": a.get("prefix")}


def alert_line(out: dict[str, Any]) -> str:
    a = out.get("recorded_alert")
    if not a:
        return "no alert recorded: the copy is checked only against the receipt"
    d = a["date"]
    when = (datetime.fromtimestamp(d, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            if isinstance(d, (int, float)) else str(d))
    prefix = a["prefix"] if a["prefix"] is not None else "none"
    return (f"recorded in the receipt: alert prefix {prefix}, Telegram message {a['message_id']} "
            f"at {when}; compare with the message on the phone")


def _record_only(rcpt: Receipt) -> dict[str, Any]:
    """TC12: no copy, so only the receipt's own fields are checked."""
    try:
        R.validate(rcpt)
    except ValueError as e:
        return _out("MISMATCH", f"receipt fields: {e}", rcpt)
    return _out("RECORD ONLY", "no copy: the receipt's own fields were checked, nothing more",
                rcpt, recorded_not_rerun=True,
                receipt_sha256=_sha(R.to_bytes(rcpt)) if rcpt["version"] == R.VERSION else None)


def _copy_hash_check(copy: bytes, rcpt: Receipt) -> tuple[str | None, str]:
    """(mismatch reason or None, the body of the copy)."""
    h = rcpt.get("hashes") or {}
    want = (h.get("file_sha256") or {}).get("value")
    got = _sha(copy)
    if got != want:
        return f"copy hash {got[:16]} differs from the receipt's file_sha256 {str(want)[:16]}", ""
    alert = rcpt.get("alert") or {}
    if alert.get("prefix") is not None and alert["prefix"] != got[:16]:
        return f"copy hash {got[:16]} differs from the prefix {alert['prefix']} sent in the alert", ""
    if rcpt["kind"] != "page":
        return None, ""
    header_sha, body = _split(copy)
    body_sha = _sha(body.encode())
    want_body = (h.get("body_sha256") or {}).get("value")
    if body_sha != header_sha or (want_body is not None and body_sha != want_body):
        return "copy body hash differs from its header or the receipt's body_sha256", ""
    return None, body


def _state_shape_ok(last: Any) -> bool:
    """last_seen is None (a first check) or a dict; versions and flagged, when present, are lists of str; target is
    a str or None. Other keys (for example "rules") are allowed."""
    if last is None:
        return True
    if not isinstance(last, dict):
        return False
    for k in ("versions", "flagged"):
        v = last.get(k)
        if k in last and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return False
    return "target" not in last or last["target"] is None or isinstance(last["target"], str)


def _package(copy: bytes, rcpt: Receipt) -> dict[str, Any]:
    pkg0 = rcpt.get("package") or {}
    if "last_seen" in pkg0 and not _state_shape_ok(pkg0["last_seen"]):
        return _out("MISMATCH", "receipt last_seen is not a state object", rcpt)
    try:
        flags = I.release_suspect(copy, rcpt.get("tags") or [],
                                  (rcpt.get("package") or {}).get("last_seen"))
    except NotImplementedError:
        return _out("RECORD ONLY", "suspect rules not built yet: the copy hash was checked, "
                    "the rules were not replayed", rcpt, recorded_not_rerun=True)
    except I.TooManyReleases as e:  # a true "too many releases" receipt stops the same way
        if str(e) == rcpt.get("rule"):
            return _out("PASS", f"copy hash matches; the rules stop as the receipt says: {e}", rcpt)
        return _out("MISMATCH", f"suspect rules stopped: {str(e)[:200]}", rcpt)
    except ValueError as e:
        return _out("MISMATCH", f"suspect rules stopped: {str(e)[:200]}", rcpt)
    fired = sorted({f["rule"] for f in flags})
    pkg = rcpt.get("package") or {}
    saved = sorted(pkg.get("rules_fired") or [])
    if fired != saved:
        return _out("MISMATCH", f"suspect rules fired {fired}, the receipt says {saved}", rcpt)
    # Q-09b-4: without a last_seen the receipt does not say which seen version it was judged
    # against, so the verdict and the pin target cannot be recomputed: RECORD ONLY, never PASS.
    # With a last_seen, an edited verdict, flag list or good target must agree with the rules
    # for the last_seen the receipt records. last_seen itself is not anchored to anything, so
    # a receipt that rewrites it to a matching state still re-checks PASS (anchoring it in
    # data the receipt cannot change is outside 09b).
    if "last_seen" not in pkg:
        return _out("RECORD ONLY", "copy hash and suspect rules match; verdict and good pin not "
                    "checked: this receipt does not record the seen version it was judged against",
                    rcpt, recorded_not_rerun=True)
    want = I.release_outcome(copy, rcpt.get("tags") or [], pkg["last_seen"])
    got = rcpt.get("verdict")
    # Q-13d-16: only a recomputed ALERT may end as UNKNOWN, and only with the fix step
    # named as the reason ("<rules>; fix not prepared: <problems>", from dispatch) and no
    # fix card sent (Q-13d-17: a card goes out only after the fix is prepared).
    if got != want["verdict"] and not (want["verdict"] == "ALERT" and got == "UNKNOWN"
                                       and "; fix not prepared: " in (rcpt.get("rule") or "")
                                       and pkg.get("card_id") is None):
        return _out("MISMATCH", f"verdict {got}, the rules give {want['verdict']}", rcpt)
    if pkg.get("good") != want["good"]:
        return _out("MISMATCH", f"good pin target {pkg.get('good')}, the rules give "
                    f"{want['good']}", rcpt)
    return _out("PASS", "copy hash and suspect rules match the receipt", rcpt)


def _old_state(out: dict[str, Any], copy: bytes, rcpt: Receipt) -> dict[str, Any]:
    """Q-13f-20: the last-check state of a receipt written before `judged` is read as no state
    now, so a receipt that no longer replays is RULES CHANGED, not MISMATCH."""
    last = (rcpt.get("package") or {}).get("last_seen")
    if out["result"] != "MISMATCH" or not (isinstance(last, dict) and _state_shape_ok(last)
                                           and "judged" not in last):
        return out
    # Q-13f-20 (SF3): only a receipt that replays to PASS under the reading from before `judged`
    # (every version the check saw may be the base) is RULES CHANGED; anything else is edited.
    before = {**rcpt, "package": {**rcpt["package"], "last_seen": {**last, "judged": list(last.get("versions") or [])}}}
    if _package(copy, before)["result"] != "PASS":
        return out
    try:
        today = I.release_outcome(copy, rcpt.get("tags") or [], last)["verdict"]
    except (ValueError, I.TooManyReleases):
        today = None
    return _out("RULES CHANGED", f"the saved state of the last check has no `judged` (it was written "
                f"before it); the rules now read it as no state: {out['reason']}", rcpt,
                today_result=today, today_rules_version=I.rules_version(), today_labelled=True)


def recheck(copy: bytes | None, previous: bytes | None, receipt: Receipt,
            rules_version: str | None = None) -> dict[str, Any]:
    rcpt = R.load(receipt)
    if rcpt["kind"] not in R.KINDS:
        raise ValueError(f"unknown receipt kind {rcpt['kind']!r}")
    if rcpt["kind"] in R.NO_COPY_KINDS:
        return _record_only(rcpt)
    if rcpt["previous"] is not None and previous is None:
        raise ValueError(NEEDS_PREVIOUS)
    if copy is None:
        return _out("MISMATCH", "the copy is missing", rcpt)
    bad, body = _copy_hash_check(copy, rcpt)
    if bad:
        return _out("MISMATCH", bad, rcpt)
    if rcpt["kind"] == "package":
        return _old_state(_package(copy, rcpt), copy, rcpt)
    prev_body = None
    if previous is not None and rcpt["previous"] is not None:
        prev_body = _split(previous)[1]
        if _sha(prev_body.encode()) != rcpt["previous"].get("body_sha256"):
            return _out("MISMATCH", "previous copy hash differs from the receipt's previous.body_sha256", rcpt)
    return _replay(body, prev_body, rcpt, rules_version or I.rules_version(), _section(copy))


def _replay(body: str, prev_body: str | None, rcpt: Receipt, today: str,
            section: dict[str, str]) -> dict[str, Any]:
    """Cleanup, diff and code rules again, then the verdict on the logged score."""
    saved = rcpt["rules_version"]
    watch = WatchConfig(slug=rcpt["watch"], url=rcpt.get("page") or "", **section)
    if prev_body is None:
        got, diff, rule = "FIRST COPY", None, None
    else:
        old, new = I.watch_clean(prev_body, watch), I.watch_clean(body, watch)
        if old == new:
            got, diff, rule = "NO CHANGE", None, None
        else:
            diff = I.watch_diff(old, new)
            sc = rcpt.get("score")
            v = I.watch_verdict(diff, {"score": sc["value"]} if sc else None, saved)
            got, rule = v["verdict"], v["rule"]
    same = (got == rcpt["verdict"] and (diff or None) == (rcpt["diff"] or None)
            and (rule is None or (rcpt["rule"] or "").startswith(rule)))
    if same:
        note = f"; replayed with rules {today}, recorded {saved}" if saved != today else ""
        return _out("PASS", f"hashes match; the verdict {got} replays on the logged score{note}", rcpt)
    if saved != today:
        return _out("RULES CHANGED", f"rules {saved} gave {rcpt['verdict']}; rules {today} give {got}",
                    rcpt, today_result=got, today_rules_version=today, today_labelled=True)
    fields = [n for n, ok in (("verdict", got == rcpt["verdict"]),
                              ("rule", rule is None or (rcpt["rule"] or "").startswith(rule)),
                              ("diff", (diff or None) == (rcpt["diff"] or None))) if not ok]
    return _out("MISMATCH", f"the replay under {saved} differs in {', '.join(fields)}: it gives {got}, "
                f"the receipt says {rcpt['verdict']}", rcpt)


# ---------- from a public /verify page ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # every 3xx becomes an HTTPError


def _get(url: str) -> bytes:
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ValueError("only http and https URLs are read")
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPHandler,
                                         urllib.request.HTTPSHandler)
    with opener.open(url, timeout=30) as r:  # noqa: S310 - scheme checked above
        data = r.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError(f"download is larger than {MAX_DOWNLOAD} bytes")
    return data


def from_url_with(url: str, fetch: Callable[[str], bytes]) -> dict[str, Any]:
    """`url` is a /verify/<receipt id> page; its `/receipt.json`, `/copy` and `/previous`
    downloads are fetched with `fetch` and re-checked."""
    base = url.rstrip("/")
    path = urllib.parse.unquote(urllib.parse.urlparse(base).path)
    if "/verify/" not in path:
        raise ValueError("the URL is not a /verify/<receipt id> page")
    url_id = path.split("/verify/", 1)[1]
    rcpt = R.load(fetch(f"{base}/receipt.json"))
    if rcpt["kind"] not in R.KINDS:
        raise ValueError(f"unknown receipt kind {rcpt['kind']!r}")
    if rcpt["id"] != url_id:
        return _out("MISMATCH", f"receipt id {rcpt['id']} does not match the URL {url_id}", rcpt)
    if rcpt["kind"] in R.NO_COPY_KINDS:
        return recheck(None, None, rcpt)
    prev = fetch(f"{base}/previous") if rcpt["previous"] is not None else None
    return recheck(fetch(f"{base}/copy"), prev, rcpt)


def from_url(url: str) -> dict[str, Any]:
    return from_url_with(url, _get)


# ---------- command line ----------

def main(argv: list[str] | None = None) -> int:
    """`verify --files <copy> <previous> <receipt>`, or `verify --from <url>`."""
    p = argparse.ArgumentParser(prog="pagelog verify")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--files", nargs="+", metavar="FILE")
    g.add_argument("--from", dest="url")
    args = p.parse_args(argv)
    try:
        if args.url:
            out = from_url(args.url)
        else:
            if len(args.files) == 2:
                print(NEEDS_PREVIOUS, file=sys.stderr)
                return 2
            if len(args.files) != 3:
                p.error("--files takes <copy> <previous> <receipt>")
            copy, previous, rcpt = (Path(f).read_bytes() for f in args.files)
            out = recheck(copy, previous, json.loads(rcpt))
    except ValueError as e:
        print(f"stop: {e}", file=sys.stderr)
        return 2
    except (OSError, KeyError, TypeError, AttributeError) as e:
        print(f"stop: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return 2
    print(f"receipt: {out['receipt_id']} ({out['stamp']})")
    print(f"{out['result']}: {out['reason']}")
    if out.get("today_labelled"):
        print(f"today ({out['today_rules_version']}): {out['today_result']} (labelled, not the record)")
    print(alert_line(out))
    return 0 if out["result"] in ("PASS", "RECORD ONLY") else 1
