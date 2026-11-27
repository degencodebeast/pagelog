"""`pagelog watch approve` and `pagelog watch accept-repo` (ticket 13g, Q-13f-8, Q-13f-11).

Each writes one key of the watch state (`judged`, `accepted_repository`) and one ledger line.
A refusal writes nothing. A watch with no state first gets a minimal one (Q-13f-28): the
versions now in the registry as seen, nothing judged, and every version Pagelog flags in
`flagged` (Q-13g-7). The read and the write of a state happen under one lock (Q-13g-10).
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from pagelog.core import config, ledger, receipt, store
from pagelog.release import flow, rules


def _doc(watch: str) -> dict[str, Any]:
    got = store.latest_copy(watch, "npm")
    if got is None:
        raise ValueError(f"no saved registry record for {watch!r}: run a check first")
    return rules.load(got[1])


def _watch_ok(watch: str) -> None:
    """Q-13g-9: a plain slug of a watch in the config; nothing is read or written before."""
    try:
        plain = store.slug(watch) == watch
    except ValueError:
        plain = False
    if not plain or not any(w.slug == watch for w in config.load().watches):
        raise ValueError(f"{watch!r} is not a watch in the config; nothing written")


def _raw(watch: str) -> dict[str, Any]:
    """The state file as it is, readable by the rules or not; {} when absent or not an object."""
    try:
        got = json.loads(flow._seen_path(watch).read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _strings(x: Any) -> list[str]:
    return [v for v in x if isinstance(v, str)] if isinstance(x, list) else []


def _latest_package(watch: str) -> dict[str, Any]:
    d = store.cache_dir(watch)
    for p in sorted((x for x in d.glob("*.json") if not x.name.endswith(".copy.json")), reverse=True) \
            if d.is_dir() else []:
        try:
            r = receipt.load(p.read_bytes())
        except (ValueError, KeyError, TypeError):
            continue
        if r.get("kind") == "package":
            return r
    return {}


def _flagged(watch: str, doc: dict[str, Any]) -> tuple[set[str], set[str], set[str]]:
    """(the versions the check flags, the ones flagged for a reason other than the repository,
    the ones any rule flags, soft rules too: approve refuses these).
    The rules run on the saved copy with the tags of the latest package receipt (none if it has
    none), plus the receipt's `bad` (Q-13g-7)."""
    pkg = _latest_package(watch)
    tags = pkg.get("tags") if isinstance(pkg.get("tags"), list) else []
    every: set[str] = set()
    other: set[str] = set()
    anyflag: set[str] = set()
    for x in rules.releases(doc):
        for f in rules.flags_for(doc, x, tags, rules.previous(doc, x)):
            anyflag.add(x)
            if f["rule"] in rules.SOFT:
                continue
            every.add(x)
            if f["rule"] != "repository_changed":
                other.add(x)
    v = rules.target(doc)
    if v:
        every |= set(rules.moved_versions(doc, v))
    anyflag |= every
    bad = (pkg.get("package") or {}).get("bad")
    if isinstance(bad, str):
        every.add(bad)
        other.add(bad)
        anyflag.add(bad)
    return every, other, anyflag


def _state_for(watch: str, doc: dict[str, Any], flags: tuple[set[str], set[str], set[str]],
               for_accept: bool = False) -> dict[str, Any]:
    """The saved state if the rules read it; else a minimal one (not written yet). A flagged
    list in the file is kept, also when the rules cannot read the rest (Q-13g-8). For
    `accept-repo`, a version flagged for a reason other than the repository stays unseen, so
    the next check still tells it (Q-13g-7)."""
    raw = _raw(watch)
    if rules._state(raw):
        return dict(raw)
    every, other, _ = flags
    state: dict[str, Any] = {
        "target": rules.target(doc), "rules": [],
        "versions": [x for x in rules.releases(doc) if not (for_accept and x in other)],
        "flagged": sorted(every | set(_strings(raw.get("flagged"))), key=lambda x: rules.semver_key(x) or (0,)),
        "judged": []}
    if isinstance(raw.get("accepted_repository"), str) and raw["accepted_repository"].strip():
        state["accepted_repository"] = raw["accepted_repository"]
    return state


def _write(watch: str, state: dict[str, Any]) -> None:
    p = flow._seen_path(watch)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(p)


def approve(watch: str, version: str) -> dict[str, Any]:
    _watch_ok(watch)
    doc = _doc(watch)
    if version not in rules.releases(doc):
        raise ValueError(f"version {version!r} is not in the registry record; nothing written")
    flags = _flagged(watch, doc)   # the slow part runs before the lock
    with ledger._locked():   # one lock for the read and the write, as `_mark_seen` (Q-13g-10)
        raw = _raw(watch)
        top = raw.get("target") if rules.semver_key(raw.get("target")) else rules.target(doc)
        if rules.semver_key(version) > rules.semver_key(top):
            raise ValueError(f"version {version!r} is above the last checked version; "
                             f"the highest you can approve is {top}; nothing written")
        if version in _strings(raw.get("flagged")) or version in flags[2]:
            raise ValueError(f"version {version!r} is flagged by Pagelog; nothing written")
        state = _state_for(watch, doc, flags)
        if version in state["flagged"]:
            raise ValueError(f"version {version!r} is flagged by Pagelog; nothing written")
        if version in state["judged"]:
            return {"watch": watch, "version": version, "approved": True, "changed": False}
        state["judged"] = sorted({*state["judged"], version}, key=lambda x: rules.semver_key(x) or (0,))
        _write(watch, state)
    ledger.append({"event": "watch_approve", "watch": watch, "version": version})
    return {"watch": watch, "version": version, "approved": True, "changed": True}


def accept_repo(watch: str, repo: str) -> dict[str, Any]:
    _watch_ok(watch)
    doc = _doc(watch)
    v = rules.target(doc)
    want = rules._key({"repository": repo})
    have = rules._key(doc["versions"][v]) if v else ""
    if not want or want != have:
        raise ValueError(f"{repo!r} is not the repository the latest release ({v}) names; nothing written")
    flags = _flagged(watch, doc)
    with ledger._locked():
        state = _state_for(watch, doc, flags, for_accept=True)
        state["accepted_repository"] = want
        _write(watch, state)
    ledger.append({"event": "watch_accept_repo", "watch": watch, "version": v, "url": repo})
    return {"watch": watch, "accepted_repository": want, "changed": True}
