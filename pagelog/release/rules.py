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
import shlex
import unicodedata
from datetime import datetime
from typing import Any
from urllib.parse import unquote, urlsplit

from pagelog.core.interfaces import TooManyReleases

RULES = ("no_matching_tag", "new_dependency", "new_install_script", "trusted_publisher_dropped",
         "repository_changed", "repository_dropped", "version_removed")
SOFT = ("version_removed", "repository_dropped")   # REVIEW only, never ALERT by themselves
# Q-13f-18 (TC71, decided "ALERT" by the builder): the level of a first check whose base already
# moved the repository (a `repository_changed` flag built by `_takeover`): "ALERT" or "REVIEW".
# This is the one place to change it. `check` names the takeover flags in its `soft_fires` set
# (indexes into the flags it returns); only they are soft at REVIEW, never a normal one.
TAKEOVER_LEVEL = "ALERT"
# Q-13f-3, default (b): a version flagged only by these rules is not added to `flagged`, so it can
# be the walk base and the good pin target. Option (a) (it is flagged) is: `DROP_ALONE = ()`.
DROP_ALONE = ("repository_dropped",)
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


_HOSTS = {"github": "github.com", "gitlab": "gitlab.com", "bitbucket": "bitbucket.org"}
_SCP = re.compile(r"[^@/\s]+@([^:/\s]+):(.+)", re.ASCII)


def _norm(m: dict[str, Any]) -> tuple[str, str] | None:
    """The repository a manifest names as (host, path), or None (no field). `urls.repo_of`
    covers GitHub: an object {type,url} or a string; `github:x/y`; bare `x/y`; `git+https`,
    `https` and `git` URLs; `.git`; a trailing slash. This adds the other forms: `git@host:x/y`,
    `ssh://`, `http://`, `gitlab:` and `bitbucket:` shorthand, and any other host; the host is
    lower case, `git+`, userinfo, port and `.git` are cut. Anything else keeps its cleaned text."""
    from pagelog.release import urls
    gh = urls.repo_of(m)
    if gh:
        return "github.com", gh
    raw = m.get("repository")
    raw = raw.get("url") if isinstance(raw, dict) else raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    u = raw.strip()
    u = u[4:] if u.startswith("git+") else u
    host = path = ""
    if "://" in u:
        p = urlsplit(u)
        host, path = (p.hostname or "").lower(), p.path
    elif _SCP.fullmatch(u):
        host, path = _SCP.fullmatch(u).group(1).lower(), _SCP.fullmatch(u).group(2)
    elif u.split(":", 1)[0] in _HOSTS and ":" in u:
        host, path = _HOSTS[u.split(":", 1)[0]], u.split(":", 1)[1]
    path = path.strip("/")
    if any(unquote(x) in (".", "..") for x in path.split("/")):   # never resolve a dot segment
        return "", clean(raw, 120)
    if host == "github.com" and path.count("/") > 1:   # a /tree/main or /issues path
        path = "/".join(path.split("/")[:2])
    path = path[:-4] if path.endswith(".git") else path
    return (host, path) if host and path else ("", clean(raw, 120))


def _repo(m: dict[str, Any]) -> str:
    """The repository a manifest names: `owner/repo` on github.com, `host/path` elsewhere,
    else its cleaned text, else "" (no field)."""
    n = _norm(m)
    return "" if not n else n[1] if n[0] in ("", "github.com") else f"{n[0]}/{n[1]}"


def _key(m: dict[str, Any]) -> str:
    """What two manifests are compared by: `_repo`, lower case on github.com."""
    n = _norm(m)
    return _repo(m).lower() if n and n[0] == "github.com" else _repo(m)


def _has_tp(m: dict[str, Any]) -> bool:
    return bool((m.get("_npmUser") or {}).get("trustedPublisher"))


def _has_prov(m: dict[str, Any]) -> bool:
    return bool(((m.get("dist") or {}).get("attestations") or {}).get("provenance"))


def repository_changed(old: dict[str, Any], new: dict[str, Any],
                       ref: dict[str, Any] | None = None) -> str | None:
    """Q-13d-D, D1 split by severity. "dropped": the base `old` names a repository and `new`
    none (REVIEW only, see `outcome`). "changed": `new` names one that differs from the one of
    `ref` (see `reference`) or from the one of the base `old`; each comparison needs both sides
    to name one. None otherwise; a repository that appears where the other side has none does
    not fire (Q-13f-1)."""
    if not _repo(new):
        return "dropped" if _repo(old) else None
    return "changed" if any(_repo(x) and _key(x) != _key(new) for x in (ref, old) if x) else None


def _pool(last: dict[str, Any]) -> list[str]:
    """Q-13f-11: the versions the reference and the base may come from: `judged` (the targets
    and walked versions of earlier checks) when the state has it, else every version seen
    (a state from before `judged`)."""
    return last["judged"] if "judged" in last else last.get("versions") or []


def _takeover_pair(doc: dict[str, Any], v: str) -> tuple[str, str] | None:
    """(the last earlier named version, the version where the repository moved), or None."""
    b = previous(doc, v)
    walk = []   # SF1: the base and the stable versions below it, MAX_WALK deep; a deeper move is missed
    while b and len(walk) <= MAX_WALK:
        walk.append(b)
        b = previous(doc, b)
    named = [x for x in walk if _repo(doc["versions"][x])]   # a version with none is skipped (W5)
    for x, y in zip(named, named[1:]):   # each named version against the last earlier named one
        if _key(doc["versions"][x]) != _key(doc["versions"][y]):   # both name one (Q-13f-1)
            return y, x
    return None


def _takeover(doc: dict[str, Any], v: str) -> list[dict[str, Any]]:
    """Q-13f-18: on a first check, the base of `v` names another repository than the last
    earlier version that names one: the move happened before Pagelog looked, and neither
    version is judged."""
    pair = _takeover_pair(doc, v)
    if not pair:
        return []
    y, x = pair
    name = doc.get("name") if isinstance(doc.get("name"), str) else ""
    return [{"rule": "repository_changed", "package": name, "version": v, "previous": previous(doc, v),
             "evidence": [f"repository differs between {y} and {x}, before the first check; "
                          "Pagelog has not judged either one",
                          f"the repository moved in {x}, {_published(doc, x)}"]}]


def moved_versions(doc: dict[str, Any], v: str) -> list[str]:
    """Q-13f-28: the versions after a first-check takeover (the moved version up to `v`)."""
    pair = _takeover_pair(doc, v)
    if not pair:
        return []
    lo, hi = semver_key(pair[1]), semver_key(v)
    return [x for x in releases(doc) if lo <= semver_key(x) <= hi]


def silent_repeat(doc: dict[str, Any], last: dict[str, Any] | None) -> bool:
    """Q-13f-28: the minimal state a first-check takeover writes (judged empty) and nothing new,
    nothing gone: the check sends nothing."""
    last = _state(last)
    return bool(last) and last.get("judged") == [] and not new_versions(doc, last) \
        and not [x for x in last.get("versions") or [] if x not in doc["versions"]]


def pinnable_base(doc: dict[str, Any], tags: list[str], v: str) -> str | None:
    """Q-13f-12 (c), Q-13f-15: on a first check the base of `v` that may be judged clean and
    pinned: it has a matching tag, `repository_changed` did not fire, and its repository equals
    its own predecessor's. None otherwise."""
    b = previous(doc, v)
    if not b or not tag_matches(doc.get("name") if isinstance(doc.get("name"), str) else "", b, tags):
        return None
    if [f for f in flags_for(doc, v, tags) if f["rule"] == "repository_changed"] or _takeover(doc, v):
        return None
    pred = previous(doc, b)
    if pred and _key(doc["versions"][b]) != _key(doc["versions"][pred]):
        return None
    return b


def judged_now(doc: dict[str, Any], last: dict[str, Any] | None,
               tags: list[str] | None = None) -> list[str]:
    """The `judged` list a check writes: the earlier ones, this target and the versions this
    check walked as new. With no state, the base joins only when it is pinnable (Q-13f-12):
    `repository_changed` did not fire and the base has a matching tag."""
    last = _state(last)
    got = set((last or {}).get("judged") or []) | set(new_versions(doc, last))
    v = target(doc)
    first_check = bool(v) and not isinstance((last or {}).get("versions"), list)
    if first_check and _takeover(doc, v):
        return sorted(got, key=lambda x: semver_key(x) or (0,))   # neither side is judged
    b = pinnable_base(doc, tags or [], v) if first_check else None
    if b:
        got.add(b)
    return sorted(got | ({v} if v else set()), key=lambda x: semver_key(x) or (0,))


def reference(doc: dict[str, Any], last: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, str]] | None:
    """Q-13f-7: with state, the reference of `repository_changed`: the highest version the last
    check saw (not above its target), still in the registry, not flagged, that names a
    repository. Never a version this check walks as new. The third part maps a repository to
    the first release above the reference that names it (the "still" line). With no state, or
    no such version, the reference is the base (see `_flags`)."""
    flagged, top = set(last.get("flagged") or []), semver_key(last.get("target"))
    ok = [x for x in _pool(last) if x in doc["versions"] and x not in flagged
          and semver_key(x) and (top is None or semver_key(x) <= top)
          and _repo(doc["versions"][x])]
    if not ok:
        return None
    rv = max(ok, key=semver_key)
    firsts: dict[str, str] = {}
    for x in releases(doc):
        if semver_key(x) > semver_key(rv) and _repo(doc["versions"][x]):
            firsts.setdefault(_key(doc["versions"][x]), x)
    return rv, doc["versions"][rv], firsts


def tag_matches(name: str, version: str, tags: list[str]) -> bool:
    return bool({version, f"v{version}", f"{name}@{version}"} & set(tags))


def flags_for(doc: dict[str, Any], version: str, tags: list[str],
              prev: str | None = None,
              first: dict[str, str] | None = None,
              ref: tuple[str, dict[str, Any], dict[str, str]] | None = None,
              accepted: str | None = None, watch: str | None = None) -> list[dict[str, Any]]:
    """Flags of `version` against `prev` (default: the release just below it). `first` maps a
    dependency to the flagged release that first added it, for the "still carries" line.
    `ref` is `reference(doc, last)` (default: the base `prev`, with no state). `accepted` is the
    `_key` of the state's `accepted_repository` ("" when unset; None with no state)."""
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
    rv, rm, firsts = ref or (prev, old, {})
    repo = repository_changed(old, new, rm)
    if repo == "changed" and accepted and _key(new) == accepted:
        repo = None   # the builder accepted this repository (Q-13f-8): it no longer fires
    if repo == "changed":
        far = _repo(rm) and _key(rm) != _key(new)   # differs from the reference, else from the base
        at, other = (rv, rm) if far else (prev, old)
        fv = firsts.get(_key(new), version)   # the first release after the reference with this URL
        flag("repository_changed", [
            f"repository still {_repo(new)}, first changed in {fv}" if fv != version and far else
            f"repository {_repo(new)} differs from {_repo(other)} at {at}"]
            + ([_accept_hint(watch or name, _repo(new))] if accepted is not None else []))
    elif repo == "dropped":
        flag("repository_dropped", [f"repository dropped: {prev} named {_repo(old)}, "
                                    f"{version} names none"])
    return out


_PART = r"[A-Za-z0-9][A-Za-z0-9._-]*"   # never a leading dash, never "." or ".."
_CLEAN_REPO = re.compile(rf"{_PART}(?:/{_PART})+", re.ASCII)
_ISO_UTC = re.compile(r"(\d{4}-\d{2}-\d{2})T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z", re.ASCII)


def _published(doc: dict[str, Any], version: str) -> str:
    """The date part of the packument `time` entry of `version`, only when the whole value is an
    ISO 8601 UTC timestamp; otherwise "publish date unknown". No raw packument text gets out."""
    t = doc.get("time")
    got = t.get(version) if isinstance(t, dict) else None
    m = _ISO_UTC.fullmatch(got) if isinstance(got, str) else None
    if m:
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                datetime.strptime(got, fmt)   # a real date and time, not just digits
                return f"published {m.group(1)}"
            except ValueError:
                continue
    return "publish date unknown"


def _accept_hint(watch: str, repo: str) -> str:
    """The line that names the accept command. Text from a package record is never printed as a
    shell command unless it is a plain host/owner/repo; both values are quoted."""
    if not (_CLEAN_REPO.fullmatch(repo) and re.fullmatch(_PART, watch, re.ASCII)):
        return "repository text not shown as a command; see the receipt"
    return ("If the project announced this move (check its old repository or release notes): "
            f"pagelog watch accept-repo {shlex.quote(watch)} {shlex.quote(repo)}")


def _state(last: Any) -> dict[str, Any] | None:
    """The state of the last check, or None (the no-state path) when it is malformed: not an
    object, has no `judged` (a state from before it), or has `versions`, `flagged` or `judged`
    present but not a list of strings."""
    if not isinstance(last, dict) or "judged" not in last:   # Q-13f-14: no `judged` = no state
        return None
    for key in ("versions", "flagged", "judged"):
        got = last.get(key)
        if key in last and not (isinstance(got, list) and all(isinstance(x, str) for x in got)):
            return None
    return last


def check(doc: dict[str, Any], tags: list[str],
          last: dict[str, Any] | None = None, watch: str | None = None,
          soft_fires: set[int] | None = None) -> list[dict[str, Any]]:
    """The flags of one check. `last` is the state of the last live check:
    {"target", "versions", "flagged"}; None (or no `versions`, or a malformed state) means no
    state. `soft_fires`, if given, is filled with the indexes of the takeover flags."""
    last = _state(last)
    v = target(doc)
    seen = last.get("versions") if isinstance(last, dict) else None
    if not isinstance(seen, list):
        if not v:
            return []
        out, tk = flags_for(doc, v, tags, watch=watch), _takeover(doc, v)
        if soft_fires is not None:
            soft_fires.update(range(len(out), len(out) + len(tk)))
        return out + tk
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
        # The rules that need no reference still run (Q-13f-11): the tag and the trusted publisher.
        free = [f for x in (new or [v]) for f in flags_for(doc, x, tags, previous(doc, x))
                if f["rule"] in ("no_matching_tag", "trusted_publisher_dropped")] if v else []
        return free + gone
    first: dict[str, str] = {}
    for fv in sorted((x for x in flagged if x in doc["versions"]), key=semver_key):
        for d in _deps(doc["versions"][fv]):
            first.setdefault(d, fv)
    ref = reference(doc, last)   # once for the walk
    acc = last.get("accepted_repository")   # read only; a value that is not a string is ignored
    accepted = _key({"repository": acc}) if isinstance(acc, str) and acc.strip() else ""
    if not new:
        return (flags_for(doc, v, tags, _below(doc, last, v), first, ref, accepted, watch) if v else []) + gone
    b = walk_base(doc, last)
    return [f for x in new for f in flags_for(doc, x, tags, b, first, ref, accepted, watch)] + gone


def _below(doc: dict[str, Any], last: dict[str, Any], v: str) -> str | None:
    """With state and nothing new: the release just below `v`, or, when that one is flagged,
    the last unflagged version seen below it (None when there is none)."""
    if "judged" in last:   # Q-13f-11: only a judged, unflagged version (not above `v`)
        ok = [x for x in last["judged"] if x in doc["versions"] and x not in (last.get("flagged") or [])
              and semver_key(x) and semver_key(x) <= semver_key(v)]   # `v` itself, once judged clean
        return max(ok, key=semver_key) if ok else None
    p = previous(doc, v)
    if p is None or p not in set(last.get("flagged") or []):
        return p
    return walk_base(doc, {**last, "target": p})


def no_clean_base(doc: dict[str, Any], last: dict[str, Any] | None) -> bool:
    """With state: the check needs an earlier version to compare with, and every candidate
    is flagged. The check then gives UNKNOWN "no clean earlier version to compare"."""
    last = _state(last)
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
    ok = [x for x in _pool(last) if x in doc["versions"] and x not in flagged
          and semver_key(x) and (top is None or semver_key(x) <= top)]
    return max(ok, key=semver_key) if ok else None


def new_versions(doc: dict[str, Any], last: dict[str, Any] | None) -> list[str]:
    """Versions published since the last check, lowest first; [] with no state."""
    last = _state(last)
    seen = last.get("versions") if isinstance(last, dict) else None
    return [x for x in releases(doc) if x not in seen] if isinstance(seen, list) else []


def tag_repo(doc: dict[str, Any], last: dict[str, Any] | None) -> str | None:
    """The GitHub `owner/repo` the tag list and the release page read: with state, the
    reference (`reference`); with none, the base. Never a version new in this check, never
    the target's own. None with no clean base."""
    v = target(doc)
    b = base(doc, last) if v else None
    if not b:
        return None
    from pagelog.release import urls
    last = _state(last)
    state = isinstance((last or {}).get("versions"), list)
    if not state and ([f for f in flags_for(doc, v, []) if f["rule"] == "repository_changed"]
                      or _takeover(doc, v)):
        return None   # a first check where the repository moved: neither side is judged
    if state and "judged" in last and not new_versions(doc, last):
        state = False   # nothing new: the target was judged before; its base is read as ever
    ref = reference(doc, last) if state else None
    return urls.repo_of(ref[1] if ref else doc["versions"][b]) if ref or not state else None


def base(doc: dict[str, Any], last: dict[str, Any] | None) -> str | None:
    """The version the check compares with (the tag rule reads its repository)."""
    last = _state(last)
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
                 flags: list[dict[str, Any]] | None = None,
                 exclude: set[str] | None = None) -> str | None:
    """TC2: the newest release below `bad` that has no suspect flag of its own, is not in
    `exclude` (versions flagged by this check or an earlier one), and carries no dependency or
    install script that a flagged release added (`flags`, default: `bad`'s)."""
    key = semver_key(bad)
    below, stable = {}, None
    for r in releases(doc):   # the release just below each one, in one pass (no sort per call)
        below[r] = stable
        stable = r if semver_key(r)[3] == 1 else stable
    deps, scripts = _carried(doc, flags if flags is not None else flags_for(doc, bad, tags))
    for v in reversed(releases(doc)):
        m = doc["versions"][v]
        if semver_key(v)[3] == 1 and semver_key(v) < key and v not in (exclude or set()) \
                and not [f for f in flags_for(doc, v, tags, below[v]) if f["rule"] not in DROP_ALONE] \
                and not set(_deps(m)) & deps and not set(_install(m).items()) & scripts:
            return v
    return None


NO_CLEAN = "no clean earlier version to compare"
NO_CLEAN_JUDGED = ("no clean judged version to compare with; the watch stays UNKNOWN until a "
                   "clean version can be compared. If you checked a version yourself (its tag and release "
                   "notes): pagelog watch approve <watch> <version>")


def _with_slug(text: str, watch: str | None) -> str:
    """Q-13g (Q-13g-4): the real watch slug in the approve hint; `<watch>` stays when there is
    none or it is not a plain slug."""
    return text.replace("<watch>", shlex.quote(watch)) if watch and re.fullmatch(_PART, watch, re.ASCII) else text


def outcome(doc: dict[str, Any], tags: list[str],
            last: dict[str, Any] | None = None, watch: str | None = None) -> dict[str, Any]:
    """What the rules decide for one check, before the agent and the pin. `dispatch` and the
    re-check both use it. `verdict` is the verdict before the pin step ("ALERT" may still end
    as UNKNOWN "fix not prepared"). `seen`: nothing new, nothing gone, and the same target and
    rules as the pointer (`state_rules`). `stopped`: the UNKNOWN text, or None."""
    last = _state(last)
    soft_fires: set[int] = set()
    try:
        flags, stopped = check(doc, tags, last, watch, soft_fires), None
    except TooManyReleases as e:
        flags, stopped = [], str(e)
    gone = [f["version"] for f in flags if f["rule"] == "version_removed"]
    if stopped is None and no_clean_base(doc, last):
        stopped = (_with_slug(NO_CLEAN_JUDGED, watch) if "judged" in (last or {}) else NO_CLEAN) + (f"; version removed: {', '.join(clean(v, 50) for v in gone)}"
                              if gone else "")
        found = [e for f in flags if f["rule"] != "version_removed" for e in f["evidence"]]
        stopped += f"; found: {'; '.join(found)}" if found else ""
        if "judged" in (last or {}) and not tags:
            stopped += "; tag rule not run: no judged repository to read tags from"
    fired = sorted({f["rule"] for f in flags})
    suspects = [f["version"] for f in flags if f["rule"] not in ("version_removed",) + DROP_ALONE]
    full = [f["version"] for i, f in enumerate(flags)
            if f["rule"] not in SOFT and not (TAKEOVER_LEVEL == "REVIEW" and i in soft_fires)]   # SOFT rules never give ALERT alone
    bad = max(full, key=semver_key) if full else None
    before = set((last or {}).get("flagged") or [])
    v = target(doc)
    flagged = sorted(before | set(suspects), key=lambda x: semver_key(x) or (0,))
    seen = bool(last) and not new_versions(doc, last) and not gone \
        and last.get("target") == target(doc) and last.get("rules") == fired
    if stopped:
        verdict = "UNKNOWN"
    elif not flags or seen:
        verdict = "NO CHANGE" if seen else "IGNORED"
    elif bad is None:
        verdict = "ALERT" if set(gone) & before else "REVIEW"
    else:
        verdict = "ALERT"
    good = good_version(doc, bad, tags, flags, set(flagged)) if verdict == "ALERT" and bad \
        else None
    pin_note = None
    if not isinstance((last or {}).get("versions"), list) and v:   # Q-13f-11: a first check
        for i, f in enumerate(flags):
            if f["rule"] == "repository_changed" and i not in soft_fires:
                f["evidence"] = [f"repository differs between {f['previous']} and {f['version']}; "
                                 "Pagelog has not judged either one"]
        b = previous(doc, v)
        if verdict == "ALERT" and bad:   # pin only the base, with its tag and no repository move
            if good == b and pinnable_base(doc, tags, v) == b:
                pin_note = (f"{b}: not judged by Pagelog before; matching tag: yes; trusted "
                            f"publisher: {'yes' if _has_tp(doc['versions'][b]) else 'no'}")
            else:
                good, pin_note = None, "no judged clean version to pin"
    moved = moved_versions(doc, v) if v and verdict == "ALERT" and not (last or {}) else []
    return {"flags": flags, "fired": fired, "stopped": stopped, "seen": seen, "bad": bad,
            "flagged": flagged, "verdict": verdict, "good": good, "pin_note": pin_note,
            "moved": moved}


def state_rules(doc: dict[str, Any], tags: list[str], flagged: list[str],
                judged: list[str] | None = None, accepted: Any = None) -> list[str]:
    """The rules the pointer keeps: what the next check with nothing new and nothing gone
    gives, so a check with a walk and one without share one key (one card per target)."""
    v = target(doc)
    state = {"target": v, "versions": releases(doc), "flagged": flagged}
    if judged is not None:
        state["judged"] = judged
    if accepted is not None:
        state["accepted_repository"] = accepted
    return sorted({f["rule"] for f in check(doc, tags, state)}) if v else []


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
