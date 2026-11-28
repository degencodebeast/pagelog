"""`release.dispatch`: one npm watch through wiring sequence 4, steps 1 to 6.

record (Apify raw, or a saved fixture for a labelled replay) -> copy saved -> tag list (code
step) -> four suspect rules -> agent -> pin plan -> fix card -> receipt. The fix card goes out
before the receipt is written, and this module writes the card's `message_id`, `date` and
`card_id` from the `CardSent` it gets back (TC54). Nothing changes a receipt after `write`.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Callable

from pagelog.core import clock, home, ledger, receipt, store
from pagelog.core import interfaces as I
from pagelog.core.interfaces import GatewayError, Receipt, Refused, WatchConfig
from pagelog.release import agent, pin, pr, rules, sources, urls

REGISTRY = "https://registry.npmjs.org"


def npm_record(package: str, cost: dict[str, Any] | None = None) -> bytes:
    """The full raw registry record through Apify `formats: ["raw"]` (byte-identical).
    `cost["usd"]` gets the run's real cost when Apify reports it."""
    if not urls.package_name_ok(package):
        raise ValueError(f"not an npm package name: {package!r}")
    return sources.apify(f"{REGISTRY}/{package}", "raw", cost)["body"].encode()


def _seen_path(watch: str) -> Path:
    return home() / "release" / f"{watch}.json"


def _seen(watch: str) -> dict[str, Any] | None:
    """The last live result told for this watch: {"target", "rules", "versions", "flagged", "judged"}.
    A pointer from before ticket 13d has no `versions`: the rules then run with no walk."""
    try:
        got = json.loads(_seen_path(watch).read_text())
    except (FileNotFoundError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def _mark_seen(watch: str, version: str, fired: list[str], versions: list[str],
               flagged: list[str], judged: list[str], accepted: Any = None) -> None:
    p = _seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex}.tmp")   # one temp name per write (Q-13g-10)
    state = {"target": version, "rules": fired, "versions": versions, "flagged": flagged,
             "judged": judged}
    if accepted is not None:   # only kept: `pagelog watch accept-repo` (13g) is what sets it
        state["accepted_repository"] = accepted
    with ledger._locked():   # the lock of `approve`: a read-modify-write there is not lost (Q-13g-10)
        try:   # Q-13g-13: what `approve` and `accept-repo` wrote since this check read the state stays
            stored = json.loads(p.read_text())
        except (FileNotFoundError, ValueError):
            stored = None
        if isinstance(stored, dict):
            more = [x for x in (stored.get("judged") if isinstance(stored.get("judged"), list) else []) if isinstance(x, str) and x not in judged]
            if more:
                state["judged"] = sorted({*judged, *more}, key=lambda x: rules.semver_key(x) or (0,))
            kept = stored.get("accepted_repository")
            if isinstance(kept, str) and kept.strip():
                state["accepted_repository"] = kept
        state["judged"] = [x for x in state["judged"] if x not in flagged]   # Q-13g-14 D1: a flag wins
        tmp.write_text(json.dumps(state))
        tmp.replace(p)


def _cost(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": items, "total": round(sum(i["usd"] for i in items), 8)}


def _tell(r: Receipt) -> None:
    try:
        sent = I.alert_send(r)
        r["alert"] = {k: sent.get(k) for k in ("message_id", "date", "prefix", "prefix_of")}
    except (NotImplementedError, GatewayError, ValueError):
        r["alert"] = None


def _write(r: Receipt, then: Callable[[], None] | None = None) -> Receipt:
    """Write the receipt; `then` runs only when the write worked (Q-13i-4)."""
    try:
        receipt.write(r)
    except Exception as e:  # a card or alert may be out already: never send a second one
        try:   # best effort: a broken ledger never stops dispatch from returning
            ledger.append({"event": "receipt_not_written", "id": r["id"], "what": type(e).__name__,
                           "message_id": (r.get("alert") or {}).get("message_id")})
        except OSError:
            pass
    else:
        if then:
            then()
    return r


def dispatch(watch: WatchConfig, replay: str | None = None) -> Receipt:
    """Check one npm watch. `replay` is a saved record path: the normal path runs on it, and the
    receipt, card and PR body say "Replay of a saved record"."""
    package = watch.npm_package or watch.slug
    stamp, now = clock.stamp(), clock.now()
    items: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    common: dict[str, Any] = {"stamp": stamp, "page": f"{REGISTRY}/{package}",
                              "fetched_utc": now.isoformat(timespec="seconds"),
                              "replay": bool(replay)}

    def unknown(why: str) -> Receipt:
        r = receipt.new("unknown", watch.slug, verdict="UNKNOWN", rule=why, cost=_cost(items),
                        refusals=refusals, **common)
        _tell(r)
        return _write(r)

    # 1. the record
    if replay:
        record = Path(replay).read_bytes()
    else:
        hold = ledger.reserve(sources.APIFY_USD, f"apify npm record {watch.slug}")
        cost: dict[str, Any] = {}
        try:
            record = npm_record(package, cost)
        except Refused as e:
            refusals.append(agent.refusal_dict(e.refusal))
            return unknown(f"record not read: refused at {e.refusal.layer}")
        except GatewayError as e:
            return unknown(f"record not read: {e}")
        finally:
            ledger.settle(hold, cost.get("usd"))  # None keeps the hold
            items.append({"what": "apify npm record", "usd": sources.billed(cost)})
    try:
        doc = rules.load(record)
    except ValueError as e:
        return unknown(f"record not usable: {e}")
    try:
        saved = store.save_copy(watch.slug, stamp, "npm", record)
    except Refused as e:
        refusals.append(agent.refusal_dict(e.refusal))
        return unknown(f"copy not saved: refused at {e.refusal.layer}")
    except GatewayError as e:
        return unknown(f"copy not saved: {e}")

    # 1b. the tag list (TC11): a code step, not the agent. The repository comes from the
    # reference version's manifest (`rules.tag_repo`): the release under check is the attacker's input.
    last = None if replay else _seen(watch.slug)
    target = rules.target(doc)
    repo, tags, tag_line = rules.tag_repo(doc, last), None, []
    if repo:
        try:
            tags, pages = sources.tags_read(repo)
            tag_line = [f"tags read: {pages} pages, {len(tags)} tags"]
        except sources.TooManyTags:
            tag_line = ["tag list not used: too many tags (more than 2000)"]
        except Refused as e:
            refusals.append(agent.refusal_dict(e.refusal))
        except GatewayError:
            pass

    # 2. suspect rules
    # The rules decide (`rules.outcome`, also used by the re-check). Seen means: nothing new,
    # nothing gone, and this target with these rules was told at a live check. A failed tag
    # read never counts as seen, so the next check reads the tags again.
    o = rules.outcome(doc, tags or [], last, watch.slug)
    flags, fired, bad, flagged = o["flags"], o["fired"], o["bad"], o["flagged"]
    may_mark = not replay and target is not None and not (repo and tags is None)

    def mark() -> None:
        if may_mark:
            judged = rules.judged_now(doc, last, tags or [])   # Q-13f-11: what this check compared and judged
            kept = ((rules._state(last) or {}).get("accepted_repository"))
            kept = kept if isinstance(kept, str) and kept.strip() else None
            _mark_seen(watch.slug, target, rules.state_rules(doc, tags or [], flagged, judged, kept),
                       rules.releases(doc), flagged, judged, kept)
    evidence = [e for f in flags for e in f["evidence"]] + rules.notes(doc, tags) + tag_line
    readme = doc.get("readme") or ((doc["versions"].get(target) or {}).get("readme") or "")
    readme = readme if isinstance(readme, str) else ""
    pkg: dict[str, Any] = {"name": package, "good": None, "bad": bad,
                           "rules_fired": fired, "evidence": evidence,
                           "base_line": o["pin_note"],
                           "card_id": None, "stopped_early": False, "exposure": None,
                           "last_seen": last}
    fields: dict[str, Any] = dict(
        copy_filename=saved.name, hashes=receipt.hash_block(saved, None), box_path=saved.box_path,
        box_file_id=saved.box_file_id, file_bytes=len(record), tags=tags,
        injection_flags=rules.injection_flags(readme), **common)

    def package_receipt(verdict: str, rule: str) -> Receipt:
        return receipt.new("package", watch.slug, verdict=verdict, rule=rule, cost=_cost(items),
                           refusals=refusals, package=pkg, **fields)

    if o["stopped"]:  # never marked: nothing goes unchecked, and it is never NO CHANGE
        r = package_receipt("UNKNOWN", o["stopped"])
        if not rules.silent_repeat(doc, last):   # Q-13f-28: a takeover already told: nothing new, say nothing
            _tell(r)
        return _write(r)
    if not flags:
        mark()
        return _write(package_receipt(o["verdict"], f"no suspect rule fired on {package} {target}"))
    if o["seen"]:  # a card for this release and these rules went out before
        return _write(package_receipt("NO CHANGE", f"{package} {target} was checked before"))
    if bad is None:  # only SOFT rules (version removed, repository dropped, a takeover at REVIEW level): one plain alert, no agent, no pin
        parts = [f"{label}: {', '.join(rules.clean(f['version'], 50) for f in flags if f['rule'] == rule)}"
                 for rule, label in (("version_removed", "version removed"),
                                     ("repository_dropped", "repository dropped"),
                                     ("repository_changed", "repository takeover"))
                 if any(f["rule"] == rule for f in flags)]
        r = package_receipt(o["verdict"], "; ".join(parts))
        if r["verdict"] == "REVIEW":   # Q-20b-4: never sent at once; the 19:00 summary shows it once
            return _write(r, then=mark)   # Q-13i-3: the pointer moves only after a written receipt
        else:   # an ALERT marks only when it was sent
            _tell(r)
            if r["alert"]:
                mark()
        return _write(r)

    # 3. the agent
    inv = agent.investigate(flags, {"watch": watch.slug, "stamp": stamp, "doc": doc,
                                    "last": last, "replay": bool(replay)})
    items += inv["cost_items"]
    refusals += inv["refusals"]
    pkg["stopped_early"] = inv["stopped_early"]
    if inv["release_copy"]:
        evidence.append(f"release page copy saved: {inv['release_copy']}")
    fields["tool_calls"] = inv["tool_calls"] + [{"tool": "cross_check", "result": inv["cross_check"]}]
    label = f"{pr.REPLAY_LABEL}: " if replay else ""
    rule = f"{label}suspect rules fired: {', '.join(pkg['rules_fired'])}"

    # 4. the pin
    good = o["good"]
    pkg["good"] = good
    if o["pin_note"]:
        evidence.append(o["pin_note"])
    added = rules.added_by(doc, flags)
    try:
        if good is None:
            raise ValueError(o["pin_note"] or "no earlier version without a suspect flag")
        plan = pin.prepare(package, good, added, dist=(doc["versions"].get(good) or {}).get("dist"))
    except Refused as e:
        refusals.append(agent.refusal_dict(e.refusal))
        plan = {"ok": False, "problems": [f"refused at {e.refusal.layer}"]}
    except (GatewayError, ValueError) as e:
        plan = {"ok": False, "problems": [str(e)[:200]]}
    if not plan["ok"]:
        r = package_receipt("UNKNOWN", f"{rule}; fix not prepared: {'; '.join(plan['problems'])}")
        _tell(r)
        if may_mark and r["alert"] and o["moved"]:   # Q-13f-28: a first-check takeover, told once
            _mark_seen(watch.slug, target, [], rules.releases(doc), o["moved"], [])
        return _write(r)
    pkg["exposure"] = pin.exposure(package, target, plan.pop("exposure_files"))["exposure"]

    # 5. the fix card, then the receipt with its message id, date and card id (TC54)
    r = package_receipt("ALERT", rule)
    card_plan = pr.plan(r, plan, inv["advisories"])
    try:
        sent = I.alert_fix_card({"receipt": r, "found": inv["found"], "plan": card_plan,
                                 "stop": inv["stop"]})
    except (NotImplementedError, GatewayError, ValueError) as e:
        # The release stays unseen, so the next check tries the card again. This check still
        # tells: one plain alert, as for any ALERT.
        ledger.append({"event": "fix_card_not_sent", "id": r["id"], "what": type(e).__name__})
        _tell(r)
    else:
        r["alert"] = {"message_id": sent.message_id, "date": sent.date,
                      "prefix": saved.file_sha256[:16], "prefix_of": "file_sha256"}
        r["package"]["card_id"] = sent.card.id
        try:
            mark()  # only a sent card marks the release seen; a failure tries again
        except OSError as e:   # Q-13g-12: the card is out; its receipt is never skipped
            try:   # the ledger line is best effort; the receipt is not
                ledger.append({"event": "release_state_not_saved", "watch": watch.slug,
                               "what": type(e).__name__})
            except OSError:
                pass
    return _write(r)
