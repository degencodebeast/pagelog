"""The pin PR (spec 6, Fix card and PR): plan text built by code, and `open_pr` through the
GitHub git data API. A refusal or an unknown result writes its own `approve` receipt; the check
receipt is never edited; nothing is retried. There is no merge call.
"""
from __future__ import annotations

import re
from typing import Any

from pagelog.core import clock, receipt, store
from pagelog.core import interfaces as I
from pagelog.core.interfaces import GatewayError, Receipt, Refused
from pagelog.release import sources
from pagelog.release.agent import claim_safe, refusal_dict

REPLAY_LABEL = "Replay of a saved record"
_BRANCH = re.compile(r"pagelog-[a-z0-9][A-Za-z0-9.-]{0,180}")


def branch(package: str, good: str, stamp: str) -> str:
    name = f"pagelog-pin-{store.slug(package)}-{good}-{stamp}"
    if not _BRANCH.fullmatch(name):
        raise ValueError(f"bad branch name {name!r}")
    return name


def title(package: str, good: str, bad: str) -> str:
    return f"Pin {package} to {good} (suspect release {bad})"


def quote(advisory: dict[str, Any]) -> str:
    """The only place the word "malicious" may appear: inside a quoted, cited advisory."""
    summary = str(advisory.get("summary") or "").replace('"', "'")
    return f'> "{summary}" (advisory {advisory.get("id")}, {advisory.get("url")})'


def body(r: Receipt, advisories: list[dict[str, Any]]) -> str:
    """Built by code from receipt fields only."""
    pkg = r["package"]
    file_hash = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
    lines = [REPLAY_LABEL, ""] if r.get("replay") else []
    lines += [claim_safe(x) for x in [
        f"Pagelog suspect rules fired on {pkg['name']} {pkg['bad']}: {', '.join(pkg['rules_fired'])}.",
        "", "Evidence (code rules):", *[f"- {e}" for e in pkg["evidence"]], "",
        f"This PR pins {pkg['name']} to {pkg['good']}, the newest version with no suspect flag.",
        f"Your repo before the pin: {pkg.get('exposure') or 'not checked'}.", "",
        f"Receipt: {r['id']}", f"Saved record: {r.get('copy_filename')}",
        f"Record SHA-256: {file_hash}", f"Rules version: {r.get('rules_version')}",
        f"Refused calls in the agent run: {len(r.get('refusals') or [])}",
        f"Check cost: USD {r['cost']['total']}"]]
    if advisories:
        lines += ["", "Advisories (quoted from OSV):", *[quote(a) for a in advisories]]
    return "\n".join(lines)


def plan(r: Receipt, pin_plan: dict[str, Any], advisories: list[dict[str, Any]]) -> dict[str, Any]:
    pkg = r["package"]
    return {"receipt_id": r["id"], "repo": pin_plan["repo"], "package": pkg["name"],
            "good": pkg["good"], "bad": pkg["bad"], "replay": bool(r.get("replay")),
            "base_sha": pin_plan["base_sha"], "base_tree": pin_plan["base_tree"],
            "files": pin_plan["files"], "diff": pin_plan["diff"],
            "branch": branch(pkg["name"], pkg["good"], r["stamp"]),
            "title": title(pkg["name"], pkg["good"], pkg["bad"]), "body": body(r, advisories)}


def _open(p: dict[str, Any], log: list[dict[str, Any]]) -> str:
    repo = sources.check_repo(p["repo"])
    if not _BRANCH.fullmatch(p["branch"]):
        raise ValueError(f"branch {p['branch']!r} does not start with pagelog-")

    def post(path: str, payload: dict[str, Any]) -> Any:
        log.append({"tool": "github", "call": f"POST {path}"})
        return sources.github(f"/repos/{repo}{path}", payload)

    tree = [{"path": name, "mode": "100644", "type": "blob",
             "sha": post("/git/blobs", {"content": text, "encoding": "utf-8"})["sha"]}
            for name, text in sorted(p["files"].items())]
    t = post("/git/trees", {"base_tree": p["base_tree"], "tree": tree})["sha"]
    c = post("/git/commits", {"message": p["title"], "tree": t, "parents": [p["base_sha"]]})["sha"]
    post("/git/refs", {"ref": f"refs/heads/{p['branch']}", "sha": c})
    approved = f"Approved: {clock.now().isoformat(timespec='seconds')}"
    pr = post("/pulls", {"title": p["title"], "head": p["branch"], "base": "main",
                         "body": f"{p['body']}\n\n{approved}"})
    return pr["html_url"]


def open_pr(card_id: str) -> Receipt:
    card = I.cards_get(card_id)
    if card.state not in ("approved", "pending"):
        raise ValueError(f"card is {card.state}: no PR")
    p = card.plan
    watch = store.slug(p["package"])
    log: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    try:
        url = _open(p, log)
    except Refused as e:
        refusals.append(refusal_dict(e.refusal))
        why = f"PR not opened: refused at {e.refusal.layer} (no retry)"
    except (GatewayError, KeyError, TypeError) as e:
        why = f"PR not opened: {str(e)[:200] or type(e).__name__} (no retry)"
    else:
        I.cards_decide(card_id, "done")
        r = receipt.new("approve", watch, rule=f"PR opened: {url}; card {card_id}; "
                        f"check receipt {card.receipt_id}", tool_calls=log, replay=p.get("replay", False))
        receipt.write(r)
        try:
            I.alert_confirm_pr(url)
        except (NotImplementedError, GatewayError):
            pass
        return r
    r = receipt.new("approve", watch, verdict="UNKNOWN", refusals=refusals, tool_calls=log,
                    rule=f"{why}; card {card_id}; check receipt {card.receipt_id}",
                    replay=p.get("replay", False))
    try:
        I.alert_send(r)
    except (NotImplementedError, GatewayError, ValueError):
        pass
    receipt.write(r)
    return r
