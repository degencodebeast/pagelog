"""The four suspect rules (spec 6, Number rule, package form; TC11). Code only, never the model.

A flag compares the target version with the version just below it (semver order, no
prereleases). The target is `dist-tags.latest`, else the highest version. The flag shape is
fixed, because `verify` replays these rules on the saved raw bytes and the saved tag list:

    {"rule": <one of RULES>, "package": <name>, "version": <target>, "previous": <version or
     None>, "evidence": [<short code-built lines>]}
"""
from __future__ import annotations

import json
import re
from typing import Any

RULES = ("no_matching_tag", "new_dependency", "new_install_script", "trusted_publisher_dropped")
INSTALL_SCRIPTS = ("preinstall", "install", "postinstall")
_SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?")
# G12: flags only, on package READMEs. No bare "score".
INJECTION = {"ignore previous": r"ignore\s+(?:all\s+)?previous", "rate this": r"rate\s+this",
             "system prompt": r"system\s+prompt", "instructions": r"instructions"}


def semver_key(v: str) -> tuple | None:
    m = _SEMVER.fullmatch(v)
    if not m:
        return None
    pre = m.group(4)
    pre_key = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")) if pre else ()
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, pre_key


def load(record: bytes | dict[str, Any]) -> dict[str, Any]:
    doc = json.loads(record) if isinstance(record, (bytes, str)) else record
    if not isinstance(doc, dict) or not isinstance(doc.get("versions"), dict):
        raise ValueError("npm record has no `versions` object")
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
    return {**(m.get("optionalDependencies") or {}), **(m.get("dependencies") or {})}


def _has_tp(m: dict[str, Any]) -> bool:
    return bool((m.get("_npmUser") or {}).get("trustedPublisher"))


def _has_prov(m: dict[str, Any]) -> bool:
    return bool(((m.get("dist") or {}).get("attestations") or {}).get("provenance"))


def tag_matches(name: str, version: str, tags: list[str]) -> bool:
    return bool({version, f"v{version}", f"{name}@{version}"} & set(tags))


def flags_for(doc: dict[str, Any], version: str, tags: list[str]) -> list[dict[str, Any]]:
    name = doc.get("name") or ""
    new = doc["versions"][version]
    prev = previous(doc, version)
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
    added = added_dependencies(doc, version)
    if added:
        flag("new_dependency", [f"{d}@{_deps(new)[d]} is new since {prev}" for d in added])
    new_s, old_s = new.get("scripts") or {}, old.get("scripts") or {}
    scripts = [s for s in INSTALL_SCRIPTS if s in new_s and s not in old_s]
    if scripts:
        flag("new_install_script", [f"{s} script is new since {prev}" for s in scripts])
    if _has_tp(old) and _has_prov(old) and not _has_tp(new) and not _has_prov(new):
        flag("trusted_publisher_dropped",
             [f"{prev} had a trusted publisher and provenance; {version} has neither"])
    return out


def added_dependencies(doc: dict[str, Any], version: str) -> list[str]:
    prev = previous(doc, version)
    if prev is None:
        return []
    return sorted(set(_deps(doc["versions"][version])) - set(_deps(doc["versions"][prev])))


def suspect(record: bytes, tags: list[str]) -> list[dict[str, Any]]:
    doc = load(record)
    v = target(doc)
    return flags_for(doc, v, tags) if v else []


def good_version(doc: dict[str, Any], bad: str, tags: list[str]) -> str | None:
    """TC2: the newest release below `bad` that has no suspect flag of its own."""
    key = semver_key(bad)
    for v in reversed(releases(doc)):
        if semver_key(v)[3] == 1 and semver_key(v) < key and not flags_for(doc, v, tags):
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
            out.append(f"evidence: {v} is in `time` ({t}) but gone from `versions`")
    return out


def injection_flags(text: str) -> list[str]:
    return [name for name, pat in INJECTION.items() if re.search(pat, text or "", re.I)]
