"""Key and login scan. Reports counts and pattern names only, never a matched value.

It reports what it found on the machine it ran on. It claims nothing about other machines.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from pagelog.core import home as pagelog_home
from pagelog.core.interfaces import ScanResult

MAX_BYTES = 1_000_000

_BOUND = r"(?<![A-Za-z0-9_])"
PATTERNS: dict[str, re.Pattern[str]] = {
    "sk-": re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}"),
    "ghp_": re.compile(_BOUND + r"ghp_[A-Za-z0-9]{36}(?![A-Za-z0-9])"),
    "github_pat_": re.compile(_BOUND + r"github_pat_[A-Za-z0-9_]{22,}"),
    "telegram bot token": re.compile(r"(?<![A-Za-z0-9])\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    "Bearer": re.compile(r"\bBearer[ \t]+[A-Za-z0-9._~+/=-]{20,}"),
    "Box token": re.compile(
        r"(?i)\bbox[\w .-]{0,20}(?:token|secret)[\"']?[ \t]*[:=][ \t]*[\"']?[A-Za-z0-9]{32}(?![A-Za-z0-9])"
    ),
}

LOGIN_KINDS = ("claude_json", "gh_config", "npmrc", "netrc")


def _login_paths(home: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    claude = home / ".claude"
    try:
        for p in sorted(claude.glob("*.json")):
            out.append(("claude_json", p))
    except OSError:
        pass
    out.append(("gh_config", home / ".config" / "gh"))
    out.append(("npmrc", home / ".npmrc"))
    out.append(("netrc", home / ".netrc"))
    return out


def _files(root: Path, counts: dict[str, int]):
    """Yield regular files under root. Never follow a link out of root."""
    try:
        real_root = root.resolve()
    except OSError:
        counts["skipped_unreadable"] += 1
        return
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False,
                                                onerror=lambda e: counts.__setitem__(
                                                    "skipped_unreadable", counts["skipped_unreadable"] + 1)):
        for name in filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                try:
                    target = p.resolve()
                    target.relative_to(real_root)
                except (OSError, ValueError):
                    counts["skipped_symlink"] += 1
                    continue
            yield p


def _scan_file(p: Path, counts: dict[str, int]) -> None:
    try:
        if p.stat().st_size > MAX_BYTES:
            counts["skipped_large"] += 1
            return
        data = p.read_bytes()
    except OSError:
        counts["skipped_unreadable"] += 1
        return
    if b"\0" in data[:8192]:
        counts["skipped_binary"] += 1
        return
    text = data.decode("utf-8", errors="ignore")
    counts["files_scanned"] += 1
    for name, rx in PATTERNS.items():
        counts[name] += sum(1 for _ in rx.finditer(text))


def scan_roots(home: Path, pl_home: Path) -> ScanResult:
    counts: dict[str, int] = {name: 0 for name in PATTERNS}
    for k in ("files_scanned", "skipped_unreadable", "skipped_binary", "skipped_large", "skipped_symlink"):
        counts[k] = 0
    for kind in LOGIN_KINDS:
        counts[f"login:{kind}"] = 0
    seen: set[Path] = set()
    targets: list[Path] = [pl_home]
    for kind, p in _login_paths(home):
        if p.exists() or p.is_symlink():
            counts[f"login:{kind}"] += 1
            targets.append(p)
    for root in targets:
        if not (root.exists() or root.is_symlink()):
            continue
        for f in _files(root, counts):
            try:
                key = f.resolve()
            except OSError:
                counts["skipped_unreadable"] += 1
                continue
            if key in seen:
                continue
            seen.add(key)
            _scan_file(f, counts)
    found = [n for n in PATTERNS if counts[n] > 0]
    return ScanResult(counts=counts, patterns=found, found=bool(found))


def run() -> ScanResult:
    return scan_roots(Path.home(), pagelog_home())


def main() -> int:
    r = run()
    c = r.counts
    if r.found:
        print("key patterns found: " + ", ".join(f"{n} x{c[n]}" for n in r.patterns))
    else:
        print("no known key pattern found")
    logins = ", ".join(f"{k} {c[f'login:{k}']}" for k in LOGIN_KINDS)
    print(f"login files present: {logins}")
    print(f"files scanned: {c['files_scanned']}; skipped: unreadable {c['skipped_unreadable']}, "
          f"binary {c['skipped_binary']}, large {c['skipped_large']}, symlink {c['skipped_symlink']}")
    print("This reports this machine only.")
    return 0
