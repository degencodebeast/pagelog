"""Decide whether a redeploy can install offline: compare the runtime part of two uv.lock files.

`redeploy.sh` runs `uv sync --frozen --no-dev --offline` against the persistent venv on the
Sprite. That works only when no runtime (non-dev) package changed since the last deploy.

    python3 -I deploy/lock_runtime.py <deployed uv.lock> <new uv.lock> <network.json or "-">
    python3 -I deploy/lock_runtime.py policy-on <network.json>    (exit 0 when a policy is on)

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


def policy_on(network_json: str | None) -> bool:
    """A policy with any domain rule is on. A missing file or `{"rules": []}` means no enforcement."""
    if not network_json:
        return False
    return any("domain" in r for r in json.loads(network_json).get("rules", []))


def check(deployed: str | None, new: str, network_json: str | None) -> tuple[int, str]:
    if deployed is None:
        return 1, "lock check: STOP: no deployed uv.lock on the Sprite; run deploy.sh first"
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
            return f.read() or None
    except FileNotFoundError:
        return None


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "policy-on":
        sys.exit(0 if policy_on(_read(sys.argv[2])) else 1)
    if len(sys.argv) != 4:
        sys.exit("usage: lock_runtime.py <deployed uv.lock> <new uv.lock> <network.json | ->")
    rc, msg = check(_read(sys.argv[1]), _read(sys.argv[2]) or "", _read(sys.argv[3]))
    print(msg)
    sys.exit(rc)
