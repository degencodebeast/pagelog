"""The pin PR (spec 6, Fix card and PR): plan text built by code, and `open_pr` through the
GitHub git data API. A refusal or an unknown result writes its own `approve` receipt; the check
receipt is never edited; nothing is retried. There is no merge call.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any

from pagelog.core import clock, ledger, receipt, store
from pagelog.core import interfaces as I
from pagelog.core.interfaces import GatewayError, Receipt, Refused, Unknown
from pagelog.release import rules, sources
from pagelog.release.agent import claim_safe, refusal_dict

REPLAY_LABEL = "Replay of a saved record"
MAX_AGE_S = 24 * 3600
BODY_EVIDENCE = 20             # evidence lines in the PR body; the rest is a count
ATTEMPT = "pr_attempt"         # first tool_calls entry of an approve receipt that called GitHub
BASE = "main"                  # the PR base branch
OPEN_PREFIX = "A pull request already exists for "


def md(text: Any, cap: int = 200) -> str:
    """Record or advisory text for one PR body line: one line, no control characters, capped,
    and `@` replaced by a full-width sign so it cannot mention anyone (G12)."""
    return rules.clean(text, cap).replace("@", "\uff20")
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
    summary = md(advisory.get("summary") or "").replace('"', "'")
    return f'> "{summary}" (advisory {md(advisory.get("id"), 60)}, {md(advisory.get("url"), 120)})'


def body(r: Receipt, advisories: list[dict[str, Any]]) -> str:
    """Built by code from receipt fields only."""
    pkg = {**r["package"], "evidence": [e for e in r["package"]["evidence"] if not (re.fullmatch(r"tags read: \d+ pages, \d+ tags", e) or e == "tag list not used: too many tags (more than 2000)")]}
    file_hash = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
    lines = [REPLAY_LABEL, ""] if r.get("replay") else []
    lines += [claim_safe(x).replace("@", "\uff20") for x in [
        f"Pagelog suspect rules fired on {pkg['name']} {pkg['bad']}: {', '.join(pkg['rules_fired'])}.",
        "", "Evidence (code rules):", *[f"- {rules.clean(e)}" for e in pkg["evidence"][:BODY_EVIDENCE]],
        *([f"- and {len(pkg['evidence']) - BODY_EVIDENCE} more lines in the receipt"]
          if len(pkg["evidence"]) > BODY_EVIDENCE else []), "",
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


def _blob_sha(text: str) -> str:
    """The git blob SHA-1 of a file text, as GitHub stores it."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _leftover(get: Any, p: dict[str, Any]) -> bool:
    """Q-12-12: a job killed at its time limit can leave the card's pin branch with no PR.
    False: no branch. True: the branch holds exactly the pin diff (parent `base_sha`, and the
    base tree with only the plan files changed). Any other branch raises Unknown naming it."""
    b = p["branch"]
    try:
        sha = get(f"/git/ref/heads/{b}")["object"]["sha"]
    except Unknown as e:
        if e.status == 404:
            return False
        raise
    deep = [n for n in p["files"] if "/" in n]
    if deep:
        raise Unknown(f"branch {b} exists; pin file {deep[0]} is not at the top level "
                      "(no deep compare)")

    def entries(tree_sha: str) -> dict[str, tuple[str, str]]:
        return {e["path"]: (e["type"], e["sha"]) for e in get(f"/git/trees/{tree_sha}")["tree"]}
    c = get(f"/git/commits/{sha}")
    want = {**entries(p["base_tree"]), **{n: ("blob", _blob_sha(t)) for n, t in p["files"].items()}}
    if [x["sha"] for x in c["parents"]] != [p["base_sha"]] or entries(c["tree"]["sha"]) != want:
        raise Unknown(f"branch {b} exists with a diff that is not the pin diff")
    return True


def _already_open(e: Unknown, repo: str, branch: str) -> bool:
    """Q-13b-13..15: GitHub's 422 for a second PR on the same head. Reads `e.body` (the masked
    reply) only here; it goes nowhere else."""
    if e.status != 422 or not e.body:
        return False
    try:
        reply = json.loads(e.body)
    except ValueError:
        return False
    if not isinstance(reply, dict) or reply.get("message") != "Validation Failed" \
            or not isinstance(reply.get("errors"), list):
        return False
    def names_head(msg: Any) -> bool:  # GitHub names the head as owner:branch
        if not isinstance(msg, str) or not msg.startswith(OPEN_PREFIX):
            return False
        rest = msg[len(OPEN_PREFIX):]
        owner, sep, head = rest.removesuffix(".").partition(":")
        return bool(sep) and owner.casefold() == repo.split("/")[0].casefold() and head == branch
    return any(isinstance(x, dict) and x.get("code") == "custom" and names_head(x.get("message"))
               for x in reply["errors"])


def _compare_url(repo: str, branch: str) -> str:
    return f"https://github.com/{repo}/compare/{BASE}...{branch}"


def _open(p: dict[str, Any], log: list[dict[str, Any]]) -> tuple[str, bool]:
    """Returns (url, opened): the new PR's URL, or, when the card's pin branch already had its
    PR (a job killed after the PR), the branch compare URL and False."""
    repo = sources.check_repo(p["repo"])
    if not _BRANCH.fullmatch(p["branch"]):
        raise ValueError(f"branch {p['branch']!r} does not start with pagelog-")

    def post(path: str, payload: dict[str, Any]) -> Any:
        log.append({"tool": "github", "call": f"POST {path}"})
        return sources.github(f"/repos/{repo}{path}", payload)

    def get(path: str) -> Any:
        log.append({"tool": "github", "call": f"GET {path}"})
        return sources.github(f"/repos/{repo}{path}")

    resumed = _leftover(get, p)
    if not resumed:  # never a second branch for one card
        tree = [{"path": name, "mode": "100644", "type": "blob",
                 "sha": post("/git/blobs", {"content": text, "encoding": "utf-8"})["sha"]}
                for name, text in sorted(p["files"].items())]
        t = post("/git/trees", {"base_tree": p["base_tree"], "tree": tree})["sha"]
        c = post("/git/commits", {"message": p["title"], "tree": t, "parents": [p["base_sha"]]})["sha"]
        post("/git/refs", {"ref": f"refs/heads/{p['branch']}", "sha": c})
    approved = f"Approved: {clock.now().isoformat(timespec='seconds')}"
    try:
        pr = post("/pulls", {"title": p["title"], "head": p["branch"], "base": BASE,
                             "body": f"{p['body']}\n\n{approved}"})
    except Unknown as e:
        if resumed and _already_open(e, repo, p["branch"]):
            return _compare_url(repo, p["branch"]), False
        raise
    return pr["html_url"], True


def _attempted(watch: str, card_id: str) -> str | None:
    """The id of an approve receipt that already called GitHub for this card, or None."""
    d = store.cache_dir(watch)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        if f.name.endswith(".copy.json"):
            continue
        try:
            r = receipt.load(f.read_bytes())
        except ValueError:
            continue
        first = (r.get("tool_calls") or [{}])[0]
        if r.get("kind") == "approve" and first.get("tool") == ATTEMPT \
                and first.get("card_id") == card_id:
            return r["id"]
    return None


def attempted(watch: str, card_id: str) -> str | None:
    """Public name of `_attempted`."""
    return _attempted(watch, card_id)


def attempted_card(card_id: str) -> bool:
    """True when an approve receipt already called GitHub for this card. KeyError for an
    unknown or unreadable card."""
    plan = I.cards_get(card_id).plan
    try:
        return attempted(store.slug(plan["package"]), card_id) is not None
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as e:
        raise KeyError(f"unreadable card or cache for {card_id}") from e


def _too_old(created_utc: str) -> bool:
    return (clock.now() - datetime.fromisoformat(created_utc)).total_seconds() > MAX_AGE_S


def open_pr(card_id: str) -> Receipt:
    """Open the pin PR for an approved card, at most once per card. Every refusal before a call
    writes a "PR not tried" receipt; a card that already had a try raises ValueError and
    writes nothing."""
    card = I.cards_get(card_id)
    p = card.plan
    watch = store.slug(p["package"])
    replay = p.get("replay", False)
    done = _attempted(watch, card_id)
    if done:
        raise ValueError(f"card {card_id} already had a PR try ({done}); no second try")
    why = None
    if card.state != "approved":
        why = f"card is {card.state}, not approved"
    elif _too_old(card.created_utc):
        why = "card is older than 24 hours"
    if why:
        r = receipt.new("approve", watch, replay=replay,
                        rule=f"PR not tried: {why}; card {card_id}; check receipt {card.receipt_id}")
        receipt.write(r)
        return r
    log: list[dict[str, Any]] = [{"tool": ATTEMPT, "card_id": card_id}]
    refusals: list[dict[str, Any]] = []
    try:
        url, opened = _open(p, log)
    except Refused as e:
        refusals.append(refusal_dict(e.refusal))
        why = f"PR failed: refused at {e.refusal.layer}; PR not opened (no retry)"
    except (GatewayError, KeyError, TypeError, ValueError) as e:
        why = f"PR failed: {str(e)[:200] or type(e).__name__}; PR not opened (no retry)"
    else:
        what = "PR opened" if opened else "PR already open"
        r = receipt.new("approve", watch, rule=f"{what}: {url}; card {card_id}; "
                        f"check receipt {card.receipt_id}", tool_calls=log, replay=replay)
        receipt.write(r)
        try:
            I.cards_decide(card_id, "done")
        except ValueError as e:
            ledger.append({"event": "card_not_done", "card_id": card_id, "what": str(e)})
        if opened:  # C4: the confirmation says "opened"; an already open PR gets none
            try:
                I.alert_confirm_pr(url)
            except (NotImplementedError, GatewayError):
                pass
        return r
    r = receipt.new("approve", watch, verdict="UNKNOWN", refusals=refusals, tool_calls=log,
                    rule=f"{why}; card {card_id}; check receipt {card.receipt_id}", replay=replay)
    try:
        I.alert_send(r)
    except (NotImplementedError, GatewayError, ValueError):
        pass
    receipt.write(r)
    return r
