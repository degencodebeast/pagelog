"""`pagelog watch approve` and `pagelog watch accept-repo` (ticket 13g, Q-13f-8, Q-13f-11).

Each writes one key of the watch state (`judged`, `accepted_repository`) and one ledger line.
A refusal writes nothing. A watch with no state first gets a minimal one (Q-13f-28): the
versions now in the registry as seen, nothing judged, nothing flagged.
"""
from __future__ import annotations

import json
from typing import Any

from pagelog.core import ledger, store
from pagelog.release import flow, rules


def _doc(watch: str) -> dict[str, Any]:
    got = store.latest_copy(watch, "npm")
    if got is None:
        raise ValueError(f"no saved registry record for {watch!r}: run a check first")
    return rules.load(got[1])


def _write(watch: str, state: dict[str, Any]) -> None:
    p = flow._seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(p)


def _state_for(watch: str, doc: dict[str, Any]) -> dict[str, Any]:
    """The saved state if the rules read it; else a minimal one (not written yet)."""
    last = flow._seen(watch)
    if rules._state(last):
        return dict(last)
    state: dict[str, Any] = {"target": rules.target(doc), "rules": [], "versions": rules.releases(doc),
                             "flagged": [], "judged": []}
    kept = (last or {}).get("accepted_repository")
    if isinstance(kept, str) and kept.strip():
        state["accepted_repository"] = kept
    return state


def approve(watch: str, version: str) -> dict[str, Any]:
    doc = _doc(watch)
    if version not in rules.releases(doc):
        raise ValueError(f"version {version!r} is not in the registry record; nothing written")
    state = _state_for(watch, doc)
    if version in state["flagged"]:
        raise ValueError(f"version {version!r} is flagged by Pagelog; nothing written")
    if version in state["judged"]:
        return {"watch": watch, "version": version, "approved": True, "changed": False}
    state["judged"] = sorted({*state["judged"], version}, key=lambda x: rules.semver_key(x) or (0,))
    _write(watch, state)
    ledger.append({"event": "watch_approve", "watch": watch, "version": version})
    return {"watch": watch, "version": version, "approved": True, "changed": True}


def accept_repo(watch: str, repo: str) -> dict[str, Any]:
    doc = _doc(watch)
    v = rules.target(doc)
    want = rules._key({"repository": repo})
    have = rules._key(doc["versions"][v]) if v else ""
    if not want or want != have:
        raise ValueError(f"{repo!r} is not the repository the latest release ({v}) names; nothing written")
    state = _state_for(watch, doc)
    state["accepted_repository"] = want
    _write(watch, state)
    ledger.append({"event": "watch_accept_repo", "watch": watch, "version": v, "url": repo})
    return {"watch": watch, "accepted_repository": want, "changed": True}
