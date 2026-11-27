"""Decide whether a redeploy can install offline: compare the runtime part of two uv.lock files.

`redeploy.sh` runs `uv sync --locked --no-dev --offline` against the persistent venv on the
Sprite. That works only when no runtime (non-dev) package changed since the last good sync.
The deployed side is the installed-lock marker that only a good `uv sync` writes.

    python3 -I deploy/lock_runtime.py <installed-lock marker> <new uv.lock> <network.json or "-">
    python3 -I deploy/lock_runtime.py policy-on <network.json>    (exit 0 on, 1 off, 2 unknown)

Prints one line that starts with "lock check: ok" or "lock check: STOP". Exit 0 or 1.
Standard library only, so it runs before any venv exists.
"""
from __future__ import annotations

import json
import sys
import tomllib

ROOT = "pagelog"


def runtime(lock_text: str) -> list[str]:
    """Sorted fingerprints of the root project's dependencies and every non-dev package it pulls in.

    Markers are ignored (a package behind a marker still counts), so the set errs on the large side.
    Dev groups (`[package.dev-dependencies]`) are never followed."""
    pkgs: dict[str, list[dict]] = {}
    for p in tomllib.loads(lock_text).get("package", []):
        pkgs.setdefault(p["name"], []).append(p)
    if ROOT not in pkgs:
        raise ValueError(f"no {ROOT} package in the lock")
    seen: set[tuple[str, str]] = set()
    todo = [(ROOT, "")]
    while todo:
        name, extra = todo.pop()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        for p in pkgs.get(name, []):
            deps = p.get("optional-dependencies", {}).get(extra, []) if extra else p.get("dependencies", [])
            for d in deps:
                todo.append((d["name"], ""))
                todo.extend((d["name"], e) for e in d.get("extra", []))
    out = []
    for name in sorted({n for n, _ in seen}):
        for p in pkgs.get(name, []):
            out.append(json.dumps({k: p.get(k) for k in
                                   ("name", "version", "source", "dependencies",
                                    "optional-dependencies", "sdist", "wheels")}, sort_keys=True))
    return sorted(out)


def policy_state(network_json: str | None) -> str:
    """"on", "off" or "unknown". None (no file) and `{"rules": []}` are off; a policy with any
    domain rule is on. An empty file, bad JSON or any other shape is unknown: never read as off."""
    if network_json is None:
        return "off"
    try:
        rules = json.loads(network_json)["rules"]
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            return "unknown"
        return "on" if any("domain" in r for r in rules) else "off"
    except Exception:  # empty, bad JSON, a list, no "rules": unknown
        return "unknown"


def policy_on(network_json: str | None) -> bool:
    return policy_state(network_json) == "on"


def check(deployed: str | None, new: str, network_json: str | None) -> tuple[int, str]:
    if policy_state(network_json) == "unknown":
        return 1, "lock check: STOP: DNS policy state unknown (network.json is empty or not a rules object); no sync"
    if deployed is None:
        return 1, ("lock check: STOP: no installed-lock marker on the Sprite, so the installed packages are "
                   "not known. With no DNS policy on, run redeploy.sh --online (builder's yes), or deploy.sh.")
    if runtime(deployed) == runtime(new):
        return 0, "lock check: ok (no runtime package changed; offline uv sync can install it)"
    if policy_on(network_json):
        return 1, ("lock check: STOP: a runtime package in uv.lock changed and the DNS policy is on, "
                   "so offline uv sync cannot download it. A short policy lift needs the builder's yes; "
                   "this script never lifts it. See deploy/README.md, DNS policy and redeploy.")
    return 1, ("lock check: STOP: a runtime package in uv.lock changed; offline uv sync cannot "
               "download it. With no DNS policy on, run redeploy.sh --online (builder's yes). "
               "See deploy/README.md, DNS policy and redeploy.")


def _read(path: str) -> str | None:
    if path == "-":
        return None
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return None


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "policy-on":
        sys.exit({"on": 0, "off": 1}.get(policy_state(_read(sys.argv[2])), 2))
    if len(sys.argv) != 4:
        sys.exit("usage: lock_runtime.py <deployed uv.lock> <new uv.lock> <network.json | ->")
    try:
        rc, msg = check(_read(sys.argv[1]), _read(sys.argv[2]) or "", _read(sys.argv[3]))
    except Exception as e:  # a lock that does not parse: unknown, never ok
        rc, msg = 1, f"lock check: STOP: uv.lock could not be read ({type(e).__name__}); no sync"
    print(msg)
    sys.exit(rc)
