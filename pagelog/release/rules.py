"""The suspect rules (spec 6, Number rule, package form; TC11; TC66 Q-13a-4). Code only, never
the model.

With no state from a last check, a flag compares the target version with the version just
below it (semver order, no prereleases). The target is `dist-tags.latest`, else the highest
version. With the state of the last check (`last`), every version published since then is
compared with the last version that check saw (at most `MAX_WALK`), and a version seen then
and gone now is flagged. The flag shape is fixed, because `verify` replays these rules on the
saved raw bytes and the saved tag list:

    {"rule": <one of RULES>, "package": <name>, "version": <target>, "previous": <version or
     None>, "evidence": [<short code-built lines>]}
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from pagelog.core.interfaces import TooManyReleases

RULES = ("no_matching_tag", "new_dependency", "new_install_script", "trusted_publisher_dropped",
         "repository_changed", "version_removed")
INSTALL_SCRIPTS = ("preinstall", "install", "postinstall")
INSTALL_FLAGS = ("gypfile", "hasInstallScript")   # `true` counts as an install script
MAX_WALK = 20
_SEMVER = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?",
                     re.ASCII)
_MAPS = ("dependencies", "optionalDependencies", "peerDependencies", "scripts")
_OBJECTS = ("_npmUser", "dist")
# G12: flags only, on package READMEs. No bare "score".
INJECTION = {"ignore previous": r"ignore\s+(?:all\s+)?previous", "rate this": r"rate\s+this",
             "system prompt": r"system\s+prompt", "instructions": r"instructions"}


def clean(text: Any, cap: int = 200) -> str:
    """One line of record text: control and format characters removed, spaces collapsed,
    length capped (G12)."""
    s = "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(text))
    s = " ".join(s.split())
    return s if len(s) <= cap else s[:cap - 3] + "..."


def semver_key(v: Any) -> tuple | None:
    if not isinstance(v, str):
        return None
    m = _SEMVER.fullmatch(v)
    if not m:
        return None
    pre = m.group(4)
    pre_key = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")) if pre else ()
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, pre_key


def load(record: bytes | dict[str, Any]) -> dict[str, Any]:
    """Parse and check the shape of every field the rules read. Any odd shape is ValueError."""
    try:
        doc = json.loads(record) if isinstance(record, (bytes, str)) else record
    except RecursionError:
        raise ValueError("npm record is nested too deep") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("versions"), dict):
        raise ValueError("npm record has no `versions` object")
    for key in ("dist-tags", "time"):
        if not isinstance(doc.get(key, {}), dict):
            raise ValueError(f"npm record `{key}` is not an object")
    latest = doc.get("dist-tags", {}).get("latest")
    if latest is not None and not isinstance(latest, str):
        raise ValueError("npm record `dist-tags.latest` is not a string")
    for v, m in doc["versions"].items():
        if not isinstance(m, dict):
            raise ValueError(f"npm record version {clean(v, 40)!r} is not an object")
        for key in _MAPS:
            got = m.get(key) or {}
            if not isinstance(got, dict) or not all(isinstance(x, str) for x in got.values()):
                raise ValueError(f"npm record {clean(v, 40)} `{key}` is not a map of strings")
        for key in _OBJECTS:
            if not isinstance(m.get(key) or {}, dict):
                raise ValueError(f"npm record {clean(v, 40)} `{key}` is not an object")
        if not isinstance((m.get("dist") or {}).get("attestations") or {}, dict):
            raise ValueError(f"npm record {clean(v, 40)} `dist.attestations` is not an object")
    return doc


def releases(doc: dict[str, Any]) -> list[str]:
    """Versions in semver order, lowest first; unparsable versions are left out."""
    return sorted((v for v in doc["versions"] if semver_key(v)), key=semver_key)


def target(doc: dict[str, Any]) -> str | None:
    latest = (doc.get("dist-tags") or {}).get("latest")
    if latest in doc["versions"] and semver_key(latest):
        return latest
    vs = releases(doc)
    return vs[-1] if vs else None


def previous(doc: dict[str, Any], version: str) -> str | None:
    key = semver_key(version)
    below = [v for v in releases(doc) if semver_key(v)[3] == 1 and semver_key(v) < key]
    return below[-1] if below else None


def _deps(m: dict[str, Any]) -> dict[str, str]:
    return {**(m.get("peerDependencies") or {}), **(m.get("optionalDependencies") or {}),
            **(m.get("dependencies") or {})}


def _install(m: dict[str, Any]) -> dict[str, str]:
    """Install scripts by name, with their text; `gypfile` and `hasInstallScript` count too."""
    s = m.get("scripts") or {}
    out = {k: s[k] for k in INSTALL_SCRIPTS if k in s}
    out.update({k: "true" for k in INSTALL_FLAGS if m.get(k) is True})
    return out


def _repo(m: dict[str, Any]) -> str:
    """The repository a manifest names: `owner/repo` on github.com, else its cleaned text,
    else "" (no field)."""
    from pagelog.release import urls
    raw = m.get("repository")
    raw = raw.get("url") if isinstance(raw, dict) else raw
    return urls.repo_of(m) or (clean(raw, 120) if isinstance(raw, str) else "")


def _has_tp(m: dict[str, Any]) -> bool:
    return bool((m.get("_npmUser") or {}).get("trustedPublisher"))


def _has_prov(m: dict[str, Any]) -> bool:
    return bool(((m.get("dist") or {}).get("attestations") or {}).get("provenance"))


def repository_changed(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Q-13d-D, default D2: both versions name a repository and the two differ.
    D1 (a missing field counts as changed) is: `return _repo(new) != _repo(old)`."""
    return bool(_repo(new) and _repo(old)) and _repo(new) != _repo(old)


def tag_matches(name: str, version: str, tags: list[str]) -> bool:
    return bool({version, f"v{version}", f"{name}@{version}"} & set(tags))


def flags_for(doc: dict[str, Any], version: str, tags: list[str],
              prev: str | None = None,
              first: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Flags of `version` against `prev` (default: the release just below it). `first` maps a
    dependency to the flagged release that first added it, for the "still carries" line."""
    name = doc.get("name") if isinstance(doc.get("name"), str) else ""
    new = doc["versions"][version]
    prev = prev or previous(doc, version)
    old = doc["versions"][prev] if prev else None
    out: list[dict[str, Any]] = []

    def flag(rule: str, evidence: list[str]) -> None:
        out.append({"rule": rule, "package": name, "version": version, "previous": prev,
                    "evidence": evidence})

    # A package that never tagged (empty list) gets a note in `notes`, not a flag.
    if tags and not tag_matches(name, version, tags):
        flag("no_matching_tag", [f"no tag {version} or v{version} in the {len(tags)} saved tags"])
    if old is None:
        return out
    added = sorted(set(_deps(new)) - set(_deps(old)))
    if added:
        flag("new_dependency", [
            f"still carries {clean(d, 100)} first added in {first[d]} "
            f"({clean(d, 100)}@{clean(_deps(new)[d], 50)}, not in {prev})"
            if (first or {}).get(d, version) != version else
            f"{clean(d, 100)}@{clean(_deps(new)[d], 50)} is new since {prev}" for d in added])
    new_i, old_i = _install(new), _install(old)
    scripts = [s for s in new_i if new_i[s] != old_i.get(s)]
    if scripts:
        flag("new_install_script", [f"{s} script {'is new' if s not in old_i else 'changed'} "
                                    f"since {prev}" for s in scripts])
    if _has_tp(old) and _has_prov(old) and not _has_tp(new) and not _has_prov(new):
        flag("trusted_publisher_dropped",
             [f"{prev} had a trusted publisher and provenance; {version} has neither"])
    if repository_changed(old, new):
        flag("repository_changed", [f"repository {_repo(new) or 'none'} differs from "
                                    f"{_repo(old) or 'none'} at {prev}"])
    return out


def check(doc: dict[str, Any], tags: list[str],
          last: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The flags of one check. `last` is the state of the last live check:
    {"target", "versions", "flagged"}; None (or no `versions`) means no state."""
    v = target(doc)
    seen = last.get("versions") if isinstance(last, dict) else None
    if not isinstance(seen, list):
        return flags_for(doc, v, tags) if v else []
    name = doc.get("name") if isinstance(doc.get("name"), str) else ""
    flagged = set(last.get("flagged") or [])
    gone = [{"rule": "version_removed", "package": name, "version": x, "previous": None,
             "evidence": [f"{clean(x, 50)} was in the registry at the last check and is gone now"
                          + (" (it was flagged)" if x in flagged else "")]}
            for x in sorted((x for x in seen if isinstance(x, str) and x not in doc["versions"]),
                            key=lambda x: semver_key(x) or (0,))]
    new = new_versions(doc, last)
    if len(new) > MAX_WALK:
        raise TooManyReleases(len(new), MAX_WALK)
    if no_clean_base(doc, last):   # never a flagged base, never the release below as a fallback
        return gone
    first: dict[str, str] = {}
    for fv in sorted((x for x in flagged if x in doc["versions"]), key=semver_key):
        for d in _deps(doc["versions"][fv]):
            first.setdefault(d, fv)
    if not new:
        return (flags_for(doc, v, tags, _below(doc, last, v), first) if v else []) + gone
    b = walk_base(doc, last)
    return [f for x in new for f in flags_for(doc, x, tags, b, first)] + gone


def _below(doc: dict[str, Any], last: dict[str, Any], v: str) -> str | None:
    """With state and nothing new: the release just below `v`, or, when that one is flagged,
    the last unflagged version seen below it (None when there is none)."""
    p = previous(doc, v)
    if p is None or p not in set(last.get("flagged") or []):
        return p
    return walk_base(doc, {**last, "target": p})


def no_clean_base(doc: dict[str, Any], last: dict[str, Any] | None) -> bool:
    """With state: the check needs an earlier version to compare with, and every candidate
    is flagged. The check then gives UNKNOWN "no clean earlier version to compare"."""
    if not isinstance((last or {}).get("versions"), list):
        return False
    if new_versions(doc, last):
        return walk_base(doc, last) is None
    v = target(doc)
    return v is not None and previous(doc, v) is not None and _below(doc, last, v) is None


def walk_base(doc: dict[str, Any], last: dict[str, Any]) -> str | None:
    """Q-13d-3, default (b): the last unflagged version seen (not above the last target) that
    is still in the registry; None means each new version is compared with the one below it.
    (a) "the last target, even if flagged" is:
    `return last.get("target") if last.get("target") in doc["versions"] else None`."""
    flagged, top = set(last.get("flagged") or []), semver_key(last.get("target"))
    ok = [x for x in last.get("versions") or [] if x in doc["versions"] and x not in flagged
          and semver_key(x) and (top is None or semver_key(x) <= top)]
    return max(ok, key=semver_key) if ok else None


def new_versions(doc: dict[str, Any], last: dict[str, Any] | None) -> list[str]:
    """Versions published since the last check, lowest first; [] with no state."""
    seen = last.get("versions") if isinstance(last, dict) else None
    return [x for x in releases(doc) if x not in seen] if isinstance(seen, list) else []


def base(doc: dict[str, Any], last: dict[str, Any] | None) -> str | None:
    """The version the check compares with (the tag rule reads its repository)."""
    v = target(doc)
    if not isinstance((last or {}).get("versions"), list):
        return previous(doc, v) if v else None
    if new_versions(doc, last):
        return walk_base(doc, last)
    return _below(doc, last, v) if v else None


def suspect(record: bytes, tags: list[str],
            last: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return check(load(record), tags, last)


def _carried(doc: dict[str, Any], flags: list[dict[str, Any]]) -> tuple[set, set]:
    """Dependencies and install scripts (name, text) that the flagged releases added."""
    deps: set = set()
    scripts: set = set()
    for f in flags:
        v, p = f["version"], f["previous"]
        if p is None or v not in doc["versions"] or p not in doc["versions"]:
            continue
        new, old = doc["versions"][v], doc["versions"][p]
        deps |= set(_deps(new)) - set(_deps(old))
        scripts |= set(_install(new).items()) - set(_install(old).items())
    return deps, scripts


def added_by(doc: dict[str, Any], flags: list[dict[str, Any]]) -> list[str]:
    return sorted(_carried(doc, flags)[0])


def good_version(doc: dict[str, Any], bad: str, tags: list[str],
                 flags: list[dict[str, Any]] | None = None) -> str | None:
    """TC2: the newest release below `bad` that has no suspect flag of its own and carries no
    dependency or install script that a flagged release added (`flags`, default: `bad`'s)."""
    key = semver_key(bad)
    deps, scripts = _carried(doc, flags if flags is not None else flags_for(doc, bad, tags))
    for v in reversed(releases(doc)):
        m = doc["versions"][v]
        if semver_key(v)[3] == 1 and semver_key(v) < key and not flags_for(doc, v, tags) \
                and not set(_deps(m)) & deps and not set(_install(m).items()) & scripts:
            return v
    return None


def notes(doc: dict[str, Any], tags: list[str] | None) -> list[str]:
    """Evidence lines that are not flags."""
    out = []
    if tags is None:
        out.append("note: no tag list was read, so the tag rule did not run")
    elif not tags:
        out.append("note: the repository has no tags; the tag rule gives a note, not a flag")
    for v, t in sorted((doc.get("time") or {}).items()):
        if v not in ("created", "modified") and v not in doc["versions"]:
            out.append(f"evidence: {clean(v, 50)} is in `time` ({clean(t, 40)}) but gone from `versions`")
    return out


def injection_flags(text: Any) -> list[str]:
    text = text if isinstance(text, str) else ""
    return [name for name, pat in INJECTION.items() if re.search(pat, text, re.I)]
