"""`release.dispatch`: one npm watch through wiring sequence 4, steps 1 to 6.

record (Apify raw, or a saved fixture for a labelled replay) -> copy saved -> tag list (code
step) -> four suspect rules -> agent -> pin plan -> fix card -> receipt. The fix card goes out
before the receipt is written, and this module writes the card's `message_id`, `date` and
`card_id` from the `CardSent` it gets back (TC54). Nothing changes a receipt after `write`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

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
    """The last live result told for this watch: {"target", "rules", "versions", "flagged"}.
    A pointer from before ticket 13d has no `versions`: the rules then run with no walk."""
    try:
        got = json.loads(_seen_path(watch).read_text())
    except (FileNotFoundError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def _mark_seen(watch: str, version: str, fired: list[str], versions: list[str],
               flagged: list[str]) -> None:
    p = _seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"target": version, "rules": fired, "versions": versions,
                               "flagged": flagged}))
    tmp.replace(p)


def _cost(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": items, "total": round(sum(i["usd"] for i in items), 8)}


def _tell(r: Receipt) -> None:
    try:
        sent = I.alert_send(r)
        r["alert"] = {k: sent.get(k) for k in ("message_id", "date", "prefix", "prefix_of")}
    except (NotImplementedError, GatewayError, ValueError):
        r["alert"] = None


def _write(r: Receipt) -> Receipt:
    try:
        receipt.write(r)
    except Exception as e:  # a card or alert may be out already: never send a second one
        ledger.append({"event": "receipt_not_written", "id": r["id"], "what": type(e).__name__,
                       "message_id": (r.get("alert") or {}).get("message_id")})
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
    # previous version's manifest: the release under check is the attacker's input.
    last = None if replay else _seen(watch.slug)
    target = rules.target(doc)
    prev = rules.base(doc, last)
    repo, tags = (urls.repo_of(doc["versions"][prev]) if prev else None), None
    if repo:
        try:
            tags = sources.tags(repo)
        except Refused as e:
            refusals.append(agent.refusal_dict(e.refusal))
        except GatewayError:
            pass

    # 2. suspect rules
    try:
        flags, stopped = rules.check(doc, tags or [], last), None
    except rules.TooManyReleases as e:
        flags, stopped = [], str(e)
    if stopped is None and rules.no_clean_base(doc, last):
        stopped = "no clean earlier version to compare"
    fired = sorted({f["rule"] for f in flags})
    # Seen means: this target with these rules was told at a live check. A failed tag read
    # never counts as seen, so the next check reads the tags again.
    seen = bool(last) and {k: last.get(k) for k in ("target", "rules")} == \
        {"target": target, "rules": fired}
    may_mark = not replay and target is not None and not (repo and tags is None)
    flagged = sorted(set((last or {}).get("flagged") or [])
                     | {f["version"] for f in flags if f["rule"] != "version_removed"},
                     key=lambda x: rules.semver_key(x) or (0,))

    def mark() -> None:
        if may_mark:
            _mark_seen(watch.slug, target, fired, rules.releases(doc), flagged)
    evidence = [e for f in flags for e in f["evidence"]] + rules.notes(doc, tags)
    readme = doc.get("readme") or ((doc["versions"].get(target) or {}).get("readme") or "")
    readme = readme if isinstance(readme, str) else ""
    suspects = [f["version"] for f in flags if f["rule"] != "version_removed"]
    bad = max(suspects, key=rules.semver_key) if suspects else None
    pkg: dict[str, Any] = {"name": package, "good": None, "bad": bad,
                           "rules_fired": fired, "evidence": evidence,
                           "card_id": None, "stopped_early": False, "exposure": None,
                           "last_seen": last}
    fields: dict[str, Any] = dict(
        copy_filename=saved.name, hashes=receipt.hash_block(saved, None), box_path=saved.box_path,
        box_file_id=saved.box_file_id, file_bytes=len(record), tags=tags,
        injection_flags=rules.injection_flags(readme), **common)

    def package_receipt(verdict: str, rule: str) -> Receipt:
        return receipt.new("package", watch.slug, verdict=verdict, rule=rule, cost=_cost(items),
                           refusals=refusals, package=pkg, **fields)

    if stopped:  # never marked: nothing goes unchecked, and it is never NO CHANGE
        r = package_receipt("UNKNOWN", stopped)
        _tell(r)
        return _write(r)
    if not flags:
        mark()
        return _write(package_receipt("NO CHANGE" if seen else "IGNORED",
                                      f"no suspect rule fired on {package} {target}"))
    if seen:  # a card for this release and these rules went out before
        return _write(package_receipt("NO CHANGE", f"{package} {target} was checked before"))
    if bad is None:  # only "version removed": one plain alert, no agent, no pin
        gone = [f["version"] for f in flags]
        r = package_receipt("ALERT" if set(gone) & set(flagged) else "REVIEW",
                            "version removed: "
                            f"{', '.join(rules.clean(v, 50) for v in gone)}")
        _tell(r)
        if r["alert"]:
            mark()
        return _write(r)

    # 3. the agent
    inv = agent.investigate(flags, {"watch": watch.slug, "stamp": stamp, "doc": doc,
                                    "replay": bool(replay)})
    items += inv["cost_items"]
    refusals += inv["refusals"]
    pkg["stopped_early"] = inv["stopped_early"]
    if inv["release_copy"]:
        evidence.append(f"release page copy saved: {inv['release_copy']}")
    fields["tool_calls"] = inv["tool_calls"] + [{"tool": "cross_check", "result": inv["cross_check"]}]
    label = f"{pr.REPLAY_LABEL}: " if replay else ""
    rule = f"{label}suspect rules fired: {', '.join(pkg['rules_fired'])}"

    # 4. the pin
    good = rules.good_version(doc, bad, tags or [], flags)
    pkg["good"] = good
    added = rules.added_by(doc, flags)
    try:
        if good is None:
            raise ValueError("no earlier version without a suspect flag")
        plan = pin.prepare(package, good, added)
    except Refused as e:
        refusals.append(agent.refusal_dict(e.refusal))
        plan = {"ok": False, "problems": [f"refused at {e.refusal.layer}"]}
    except (GatewayError, ValueError) as e:
        plan = {"ok": False, "problems": [str(e)[:200]]}
    if not plan["ok"]:
        r = package_receipt("UNKNOWN", f"{rule}; fix not prepared: {'; '.join(plan['problems'])}")
        _tell(r)
        return _write(r)
    pkg["exposure"] = pin.exposure(package, target, plan.pop("exposure_files"))["exposure"]

    # 5. the fix card, then the receipt with its message id, date and card id (TC54)
    r = package_receipt("ALERT", rule)
    card_plan = pr.plan(r, plan, inv["advisories"])
    try:
        sent = I.alert_fix_card({"receipt": r, "found": inv["found"], "plan": card_plan})
    except (NotImplementedError, GatewayError, ValueError) as e:
        # The release stays unseen, so the next check tries the card again. This check still
        # tells: one plain alert, as for any ALERT.
        ledger.append({"event": "fix_card_not_sent", "id": r["id"], "what": type(e).__name__})
        _tell(r)
    else:
        r["alert"] = {"message_id": sent.message_id, "date": sent.date,
                      "prefix": saved.file_sha256[:16], "prefix_of": "file_sha256"}
        r["package"]["card_id"] = sent.card.id
        mark()  # only a sent card marks the release seen; a failure tries again
    return _write(r)
