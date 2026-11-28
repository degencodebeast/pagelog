"""Pin plan (TC2): one npm run on the demo repo's files, then a diff check. Never runs the
package's code (`--ignore-scripts`, `--package-lock-only`).

The npm run is seam S7: tests swap `RUNNER` for a fake that returns a lockfile written once
by a real npm run.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import tempfile
from typing import Any, Callable

from pagelog.core import interfaces as I
from pagelog.core.interfaces import Unknown
from pagelog.release import rules, sources, urls

FILES = ("package.json", "package-lock.json")
NPM_FLAGS = ("--save-exact", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund")
REGISTRY = "https://registry.npmjs.org/"


def demo_repo() -> str:
    """`owner/name` of the demo repo: the `demo_repo` key in config.toml (Q-13a-3 B). The
    value is checked here, because a hand-edited config.toml is not checked at load."""
    repo = I.config_load().demo_repo
    if not repo:
        raise ValueError("demo_repo is not set in config.toml: no demo repository to read")
    return I.config_check_repo(repo)


def npm_install(package: str, good: str, files: dict[str, str]) -> dict[str, str]:
    """The real runner: a temporary folder, no user npmrc (no token), no retry."""
    with tempfile.TemporaryDirectory() as d:
        for name, text in files.items():
            with open(os.path.join(d, name), "w") as fh:
                fh.write(text)
        open(os.path.join(d, ".npmrc"), "w").close()
        env = {"PATH": os.environ.get("PATH", ""), "HOME": d,
               "npm_config_userconfig": os.path.join(d, ".npmrc"),
               "npm_config_cache": os.path.join(d, ".npm-cache")}
        cmd = ["npm", "install", f"{package}@{good}", *NPM_FLAGS, "--fetch-retries=0",
               "--no-update-notifier", f"--registry={REGISTRY}"]
        try:
            p = subprocess.run(cmd, cwd=d, env=env, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unknown(f"npm did not run: {type(e).__name__} (no retry)") from e
        if p.returncode != 0:
            raise Unknown(f"npm install exited {p.returncode}: {p.stderr.strip()[-200:]} (no retry)")
        out = {}
        for name in FILES:
            with open(os.path.join(d, name)) as fh:
                out[name] = fh.read()
        return out


RUNNER: Callable[[str, str, dict[str, str]], dict[str, str]] = npm_install


# ---------- ranges and exposure ----------

_RANGE = re.compile(r"(\^|~|=)?v?([0-9]+)\.([0-9]+)\.([0-9]+)", re.ASCII)


def satisfies(rng: str, version: str) -> bool | None:
    """Caret, tilde and exact ranges; None for any other form."""
    k = rules.semver_key(version)
    m = _RANGE.fullmatch((rng or "").strip())
    if k is None or m is None:
        return None
    if k[3] == 0:  # a prerelease only matches its exact version
        return rng.strip().lstrip("=v") == version
    op, a, b, c = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
    low = (a, b, c)
    if op in (None, "="):
        return k[:3] == low
    if op == "~":
        return low <= k[:3] < (a, b + 1, 0)
    high = (a + 1, 0, 0) if a else ((0, b + 1, 0) if b else (0, 0, c + 1))
    return low <= k[:3] < high


def _section(pkg: dict[str, Any], package: str) -> str | None:
    for s in ("dependencies", "devDependencies", "optionalDependencies"):
        if package in (pkg.get(s) or {}):
            return s
    return None


_NUM = r"(?:0|[1-9][0-9]*)"
_LOCK_VERSION = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?")


def _lock_version(v: Any) -> str | None:
    """A lockfile version is printed only when it is strict plain semver, short, and free of
    "safe": no leading zero, no empty or hyphen-only identifier."""
    m = _LOCK_VERSION.fullmatch(v) if isinstance(v, str) and len(v) <= 40 else None
    if m is None or "safe" in v.lower() or rules.semver_key(v) is None:
        return None
    pre, build = (m.group(1) or "").split("."), (m.group(2) or "").split(".")
    if m.group(1) is not None and not all(
            re.search("[0-9A-Za-z]", i) and not (i.isdigit() and len(i) > 1 and i[0] == "0")
            for i in pre):
        return None
    if m.group(2) is not None and not all(re.search("[0-9A-Za-z]", i) for i in build):
        return None
    return v


def _lockfile_part(lock: Any, package: str, bad: str) -> tuple[str | None, str]:
    """The top-level locked version and the lockfile words (v2 and v3 `packages` map)."""
    if not isinstance(lock, dict):
        return None, "lockfile not read"
    pkgs = lock.get("packages")
    if not isinstance(pkgs, dict):
        return None, "lockfile not read" if lock else "no lockfile entry"
    top_key, tail = f"node_modules/{package}", f"/node_modules/{package}"
    top, nested = None, []
    for key, entry in pkgs.items():
        if key != top_key and not key.endswith(tail):
            continue
        version = _lock_version(entry.get("version") if isinstance(entry, dict) else None)
        if version is None:
            return None, "lockfile not read"
        if key == top_key:
            top = version
        else:
            nested.append(version)
    mark = lambda v: f"{v} (the suspect version)" if v == bad else v
    if top is not None:
        words = f"lockfile pins {mark(top)}"
        if bad in nested:
            words += f"; lockfile also holds {mark(bad)} under another package"
        return top, words
    if nested:
        found = sorted(set(nested), key=lambda v: (v != bad, rules.semver_key(v)))
        shown = ", ".join(mark(v) for v in found[:5])
        more = f" and {len(found) - 5} more" if len(found) > 5 else ""
        return None, f"lockfile holds {shown}{more} under other packages"
    return None, "no lockfile entry"


def exposure(package: str, bad: str, files: dict[str, str]) -> dict[str, Any]:
    """"range allows X; lockfile pins Y" and its parts, from package.json and the lockfile."""
    pkg = json.loads(files.get("package.json") or "{}")
    lock = json.loads(files.get("package-lock.json") or "{}")
    sec = _section(pkg, package)
    rng = pkg[sec][package] if sec else None
    locked, second = _lockfile_part(lock, package, bad)
    hit = satisfies(rng, bad) if isinstance(rng, str) and rng else None
    first = ("not a direct dependency" if rng is None else
             {True: f"range allows {bad}", False: f"range does not allow {bad}", None: "range not read"}[hit])
    return {"range": rng if hit is not None else None, "locked": locked, "exposure": f"{first}; {second}"}


# ---------- the diff check ----------

def _without(d: dict[str, Any], sec: str, key: str) -> dict[str, Any]:
    d = json.loads(json.dumps(d))
    (d.get(sec) or {}).pop(key, None)
    return d


def diff_check(package: str, good: str, before: dict[str, str], after: dict[str, str],
               added: list[str], dist: dict[str, Any] | None = None) -> list[str]:
    """TC2: allow only the package.json pin line, `packages[""].dependencies.<pkg>`, and the
    lockfile entries of the package and of dependencies the suspect release added.
    TC92: the package entry's `resolved` and `integrity` must equal `dist.tarball` and
    `dist.integrity` of `good` in the registry record already read.
    TC94: an entry nested under the package (`node_modules/<pkg>/...`) may only stay equal
    or go away.
    Returns the problems; an empty list passes."""
    bad: list[str] = []
    b_pkg, a_pkg = json.loads(before["package.json"]), json.loads(after["package.json"])
    sec = _section(b_pkg, package)
    if sec is None:
        return [f"{package} is not in package.json"]
    if (a_pkg.get(sec) or {}).get(package) != good:
        bad.append(f"package.json does not pin {package} to exactly {good}")
    if _without(b_pkg, sec, package) != _without(a_pkg, sec, package):
        bad.append("package.json changed outside the pin")
    lines = [x for x in difflib.unified_diff(before["package.json"].splitlines(),
                                             after["package.json"].splitlines(), lineterm="", n=0)
             if x[:1] in "+-" and not x.startswith(("+++", "---"))]
    if len(lines) != 2:
        bad.append(f"package.json diff has {len(lines)} changed lines, not one pin line")
    b_lock, a_lock = json.loads(before["package-lock.json"]), json.loads(after["package-lock.json"])
    if {k: v for k, v in b_lock.items() if k != "packages"} != \
            {k: v for k, v in a_lock.items() if k != "packages"}:
        bad.append("lockfile changed outside `packages`")
    bp, ap = b_lock.get("packages") or {}, a_lock.get("packages") or {}
    root_b, root_a = bp.get("", {}), ap.get("", {})
    if (root_a.get(sec) or {}).get(package) != good:
        bad.append(f'lockfile packages[""].{sec}.{package} is not {good}')
    if _without(root_b, sec, package) != _without(root_a, sec, package):
        bad.append('lockfile packages[""] changed outside the pin')
    def under(key: str, names: list[str]) -> bool:
        return any(key == f"node_modules/{n}" or key.startswith(f"node_modules/{n}/node_modules/")
                   for n in names)
    top = f"node_modules/{package}"
    for key in sorted(set(bp) | set(ap)):
        if key in ("", top) or bp.get(key) == ap.get(key):
            continue
        if key.startswith(f"{top}/") and key not in ap:
            continue  # a nested entry of the package may only go away
        if under(key, list(added)) and key not in ap:
            continue  # a dependency the suspect release added may only go away
        bad.append(f"lockfile entry {key} changed")
    entry = ap.get(top) or {}
    if entry.get("version") != good:
        bad.append(f"lockfile does not hold {package} {good}")
    dist = dist or {}
    tarball, integrity = dist.get("tarball"), dist.get("integrity")
    if not (isinstance(tarball, str) and tarball and isinstance(integrity, str) and integrity):
        bad.append(f"registry record has no dist.tarball or dist.integrity for {package} {good}")
    else:
        if entry.get("resolved") != tarball:
            bad.append(f"lockfile {package} resolved is not {tarball}")
        if entry.get("integrity") != integrity:
            bad.append(f"lockfile {package} integrity is not the registry integrity of {good}")
    return bad


def changed_lines(before: dict[str, str], after: dict[str, str]) -> list[str]:
    out = []
    for name in FILES:
        for x in difflib.unified_diff(before[name].splitlines(), after[name].splitlines(),
                                      f"a/{name}", f"b/{name}", lineterm="", n=0):
            out.append(x)
    return out


def prepare(package: str, good: str, added: list[str] | None = None,
            repo: str | None = None, dist: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read the repo files, run npm once, check the diff. `ok` False means no card. `dist`:
    the good version's `dist` from the registry record already read (TC92)."""
    if not urls.package_name_ok(package) or not rules.semver_key(good):
        raise ValueError(f"refusing to pin {package!r} to {good!r}")
    repo = repo or demo_repo()
    got = sources.repo_files(repo, FILES)
    before = got["files"]
    missing = [f for f in FILES if f not in before]
    if missing:
        return {"ok": False, "problems": [f"repo has no {', '.join(missing)}"], "repo": repo}
    after = RUNNER(package, good, dict(before))
    problems = diff_check(package, good, before, after, list(added or []), dist=dist)
    return {"ok": not problems, "problems": problems, "repo": repo, "package": package,
            "good": good, "base_sha": got["base_sha"], "base_tree": got["base_tree"],
            "files": after, "diff": changed_lines(before, after),
            "exposure_files": before}
