"""The page check job: fetch, copy, compare, verdict, tell, receipt (wiring sequences 1 to 3).

Spend goes through `core.ledger.reserve` (in `fetching` and `scoring`). The baseline is a
pointer file: only a check whose verdict is not UNKNOWN moves it (Q-01-3), so a change that
could not be scored is compared again next time and is never lost.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pagelog.core import clock, config, home, ledger, receipt, rules, store
from pagelog.core import interfaces
from pagelog.core.interfaces import (BudgetExhausted, GatewayError, Receipt, Refusal, Refused,
                                     SavedCopy, Unknown, WatchConfig)
from pagelog.watch import fetching, scoring, text

_SEP = "-->\n\n"


def verdict(change: dict[str, Any], score: dict[str, Any] | None,
            rules_version: str) -> dict[str, Any]:
    """Code rules decide. The score is advice; an injection flag never changes the result."""
    removed, added = change["removed"], change["added"]
    c = text.classify(removed, added)
    flags = text.injection_flags(removed + added)
    notes = text.zone_notes(removed + added)
    value = (score or {}).get("score")
    if c["forced"]:
        v, rule = "ALERT", "number rule: a number on a unit or date line changed (code rule)"
        if notes:
            rule += "; " + "; ".join(notes)
    elif c["exempt_only"]:
        v, rule = "IGNORED", "only ignored numbers changed (code rule)"
    elif value in (0, 1, 2):
        v, rule = {0: "IGNORED", 1: "REVIEW", 2: "ALERT"}[value], f"score {value}"
    else:
        v = "UNKNOWN"
        rule = ("text changed (the hashes differ) but the scorer gave no score and no code rule "
                "fired; the old copy stays the baseline and is compared again next check")
    return {"verdict": v, "rule": rule, "forced": c["forced"], "injection_flags": flags,
            "zone_notes": notes, "rules_version": rules_version}


# ---------- copies and the baseline ----------

def _copy_bytes(w: WatchConfig, fetched_utc: str, res: dict[str, Any], body_sha: str) -> bytes:
    head = [f"source: {w.url}", f"fetched_utc: {fetched_utc}"]
    if res["run_id"]:
        head += [f"apify_run: {res['run_id']}", f"apify_dataset: {res['dataset_id']}"]
    if res["status"] is not None:
        head.append(f"fetch_status: {res['status']}")
    if res.get("replay"):
        head.append("replay: true")
    if res["loaded_url"]:
        head.append(f"loaded_url: {res['loaded_url']}")
    # The receipt has no field for the section markers; the re-check reads them here.
    if w.section_start:
        head.append(f"section_start: {json.dumps(w.section_start)}")
    if w.section_end:
        head.append(f"section_end: {json.dumps(w.section_end)}")
    head.append(f"body_sha256: {body_sha}")
    return ("<!-- pagelog copy\n" + "\n".join(head) + "\n" + _SEP + res["body"]).encode()


def _split(data: bytes) -> tuple[str, str]:
    """(body_sha256 from the header, body)."""
    head, _, body = data.decode().partition(_SEP)
    m = re.search(r"^body_sha256: ([0-9a-f]{64})$", head, re.M)
    return (m.group(1) if m else ""), body


def _pointer(slug: str) -> Path:
    return home() / "baseline" / f"{slug}.json"


def _previous(slug: str) -> dict[str, Any] | None:
    try:
        ptr = json.loads(_pointer(slug).read_text())
    except FileNotFoundError:
        return None
    sha, body = _split(store.read_cache(slug, ptr["name"]))
    if hashlib.sha256(body.encode()).hexdigest() != sha or sha != ptr["body_sha256"]:
        raise ValueError(f"previous copy {ptr['name']} does not match its body_sha256")
    return {**ptr, "body": body}


def _move_baseline(slug: str, saved: SavedCopy, body_sha: str) -> None:
    p = _pointer(slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"name": saved.name, "box_path": saved.box_path,
                               "box_file_id": saved.box_file_id, "body_sha256": body_sha}))
    tmp.replace(p)


# ---------- one check ----------

def _refusal(r: Refusal) -> dict[str, Any]:
    return {"call": r.call, "layer": r.layer, "status": r.status, "body": r.body}


_key_scan: dict[str, Any] | None = None  # this run's scan: counts and pattern names only


class _Run:
    """State of one `check()` call. `sent` holds the watches that got an alert in this run: no
    second alert (G32, TC56). It is per call, so two checks in one process never block each other."""

    def __init__(self) -> None:
        self.sent: set[str] = set()


def _tell(rcpt: Receipt, run: _Run) -> dict[str, Any] | None:
    """ALERT and UNKNOWN go out at once through `alert.send`, which writes its own ledger line
    when it cannot send. Not built or refused: no alert on the receipt, never a crash."""
    try:
        sent = interfaces.alert_send(rcpt)
    except (NotImplementedError, Refused, Unknown):
        return None
    run.sent.add(rcpt["watch"])
    return {"message_id": sent.get("message_id"), "date": sent.get("date"),
            "prefix": sent.get("prefix"), "prefix_of": sent.get("prefix_of")}


def _sent_since(day: str, mark: int | None, slug: str) -> bool | None:
    """True when an alert or a fix card for `slug` went out after ledger line `mark` (G32).
    The alert module writes one `alert` or `fix_card` line per send, with `receipt_id`
    `<watch>/<stamp>`. Only lines after `mark` count: an earlier run's alert hides nothing.
    If the Lagos day changed during the dispatch, the whole new day counts too. When the ledger
    cannot be read (no mark, or a damaged line), say None: the caller sends the UNKNOWN alert
    with the line "may repeat an earlier alert" (Q-07d-2 B)."""
    if mark is None:
        return None
    try:
        lines = ledger.read(day)[mark:]
        now_day = clock.lagos_day()
        if now_day != day:
            lines += ledger.read(now_day)
    except Exception:
        return None
    return any(e.get("event") in ("alert", "fix_card")
               and str(e.get("receipt_id", "")).startswith(slug + "/") for e in lines)


def _scan_once() -> dict[str, Any] | None:
    """One key scan per run (not per watch). Counts and pattern names only. Not built or any
    error: one ledger line and `key_scan: null`; the job goes on."""
    try:
        r = interfaces.scan_run()
        return {"counts": dict(r.counts), "patterns": list(r.patterns), "found": r.found}
    except Exception as e:
        ledger.append({"event": "key_scan_failed", "what": type(e).__name__})
        return None


def _finish(rcpt: Receipt, run: _Run) -> Receipt:
    rcpt["key_scan"] = _key_scan
    if rcpt["verdict"] in ("ALERT", "UNKNOWN"):
        rcpt["alert"] = _tell(rcpt, run)
    try:
        receipt.write(rcpt)
    except Exception as e:  # the alert may be out already; never send another
        what = str(e) if isinstance(e, GatewayError) else type(e).__name__
        ledger.append({"event": "receipt_not_written", "id": rcpt["id"], "what": what,
                       "message_id": (rcpt["alert"] or {}).get("message_id")})
    return rcpt


def _cost(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": items, "total": round(sum(i["usd"] for i in items), 8)}


def _unknown(w: WatchConfig, reason: str, common: dict[str, Any], items: list[dict[str, Any]],
             refusals: list[dict[str, Any]], run: _Run) -> Receipt:
    r = receipt.new("unknown", w.slug, verdict="UNKNOWN", rule=reason, cost=_cost(items),
                    refusals=refusals, **common)
    return _finish(r, run)


def _check_one(w: WatchConfig, replay: str | None, run: _Run) -> Receipt:
    stamp, now = clock.stamp(), clock.now()
    if replay:
        res = {"ok": True, "replay": True, "body": Path(replay).read_text(), "status": None,
               "loaded_url": None,
               "run_id": None, "dataset_id": None, "cost_usd": 0.0, "reason": None, "refusal": None}
    else:
        res = fetching.fetch(w)  # BudgetExhausted stops the job
    items = [{"what": "apify fetch", "usd": res["cost_usd"]}] if res["cost_usd"] else []
    refusals = [_refusal(res["refusal"])] if res["refusal"] else []
    common = {"stamp": stamp, "page": w.url, "fetched_utc": now.isoformat(timespec="seconds"),
              "region_note": w.region_note or None,
              "render": {"wait_ms": w.render_wait_ms} if w.render_wait_ms else None,
              "replay": bool(replay), "fetch": {"status": res["status"], "loaded_url": res["loaded_url"]},
              "apify_run": res["run_id"], "apify_dataset": res["dataset_id"]}
    if not res["ok"]:
        return _unknown(w, res["reason"], common, items, refusals, run)
    body_sha = hashlib.sha256(res["body"].encode()).hexdigest()
    lost = False
    try:
        prev = _previous(w.slug)
    except (ValueError, OSError, KeyError):  # pointer or cached copy damaged or missing
        prev, lost = None, True
        if not replay:  # a replay takes no baseline: no lost line, no alert
            ledger.append({"event": "baseline_lost", "watch": w.slug,
                           "what": "previous copy missing from the cache; new baseline"})
    try:
        saved = store.save_copy(w.slug, stamp, "page",
                                _copy_bytes(w, common["fetched_utc"], res, body_sha))
    except Refused as e:
        return _unknown(w, f"copy not saved: refused at {e.refusal.layer}", common, items,
                        refusals + [_refusal(e.refusal)], run)
    except Unknown as e:  # includes NotVerified (Box SHA-1 differs)
        return _unknown(w, f"copy not saved: {e}", common, items, refusals, run)

    diff = sc = None
    if prev is None:
        v = {"verdict": "FIRST COPY", "injection_flags": [],
             "rule": ("previous copy missing from the cache; new baseline" if lost
                      else "no previous copy: nothing to compare, no score")}
    else:
        old, new = text.clean(prev["body"], w), text.clean(res["body"], w)
        if old == new:
            v = {"verdict": "NO CHANGE", "rule": "cleaned text is equal: no score call",
                 "injection_flags": []}
        else:
            diff = text.diff(old, new)
            if not replay and not text.classify(diff["removed"], diff["added"])["exempt_only"]:
                sc = scoring.score({"url": w.url, **diff})
                if sc["cost_usd"]:
                    items.append({"what": "scorer", "usd": sc["cost_usd"]})
                if sc["refusal"]:
                    refusals.append(_refusal(sc["refusal"]))
            v = verdict(diff, sc, rules.VERSION)
            if sc and sc["score"] is None:
                v["rule"] += f"; score missing: {sc['error']}"
    if v["verdict"] != "UNKNOWN" and not replay:  # a replay never moves the live baseline
        _move_baseline(w.slug, saved, body_sha)
    score_field = None
    if sc:
        score_field = {"value": sc["score"], "reason": sc["reason"] or sc["error"],
                       "requested_model": sc["requested_model"], "routed_model": sc["model"],
                       "provider": sc["provider"], "tokens": sc["usage"], "cost": sc["cost_usd"]}
        if sc.get("cost_usd") is not None and not sc.get("cost_reported", True):
            score_field["cost_note"] = "cost not reported"
    r = receipt.new(
        "page", w.slug, verdict=v["verdict"], rule=v["rule"], score=score_field, diff=diff,
        cost=_cost(items), refusals=refusals, injection_flags=v["injection_flags"],
        previous=({"box_path": prev["box_path"], "box_file_id": prev["box_file_id"],
                   "body_sha256": prev["body_sha256"]} if prev else None),
        copy_filename=saved.name, hashes=receipt.hash_block(saved, body_sha),
        box_path=saved.box_path, box_file_id=saved.box_file_id,
        file_bytes=len(_copy_bytes(w, common["fetched_utc"], res, body_sha)), **common)
    if lost and not replay:  # the receipt stays FIRST COPY; the alert says what was lost (Q-07-4 B)
        r["alert"] = _tell({**r, "verdict": "UNKNOWN", "rule": "baseline lost, new baseline taken"}, run)
    return _finish(r, run)


def check(watch_id: str | None = None, replay: str | None = None) -> list[Receipt]:
    """Check one watch or all. `replay` is a saved page body used instead of a fetch (the
    receipt says `replay: true`). `npm` watches go to the release flow (TC22, TC61)."""
    watches = [w for w in config.load().watches if watch_id in (None, w.slug)]
    if watch_id and not watches:
        raise ValueError(f"no watch {watch_id!r}")
    global _key_scan
    _key_scan = _scan_once() if any(w.kind != "npm" for w in watches) else None  # npm: no page scan
    out: list[Receipt] = []
    run = _Run()
    for w in watches:
        day = clock.lagos_day()
        mark: int | None = None
        try:
            if w.kind == "npm":
                try:
                    mark = len(ledger.read(day))
                except Exception:  # unreadable ledger: still dispatch, see _sent_since
                    pass
                out.append(interfaces.release_dispatch(w, replay=replay))
            else:
                out.append(_check_one(w, replay, run))
        except BudgetExhausted as e:
            ledger.append({"event": "check_skipped", "watch": w.slug, "what": str(e)})
            break
        except Exception as e:  # one watch's bug must not stop the others
            seen = _sent_since(day, mark, w.slug) if w.kind == "npm" and w.slug not in run.sent \
                else w.slug in run.sent
            if seen:  # an alert is out: no second one
                ledger.append({"event": "check_failed", "watch": w.slug, "what": type(e).__name__})
                continue
            reason = f"check failed: {type(e).__name__}: {e}"
            if seen is None:  # the ledger cannot say: send, and say the alert may repeat
                reason += "; may repeat an earlier alert"
            try:
                out.append(_unknown(w, reason,
                                    {"stamp": clock.stamp(), "page": w.url, "replay": bool(replay),
                                     "fetched_utc": clock.now().isoformat(timespec="seconds")},
                                    [], [], run))
                failed = seen is None
            except Exception:
                failed = True
            if failed:
                ledger.append({"event": "check_failed", "watch": w.slug, "what": type(e).__name__})
    return out
