"""Key and login scan. Reports counts and pattern names only, never a matched value.

It reports what it found on the machine it ran on. It claims nothing about other machines.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from pagelog.core import home as pagelog_home
from pagelog.core.interfaces import ScanResult

MAX_BYTES = 1_000_000

_BOUND = r"(?<![A-Za-z0-9_])"
_TOKCH = r"A-Za-z0-9_-"
PATTERNS: dict[str, re.Pattern[str]] = {
    # key-like body: a digit and a letter, and not a lowercase hyphen slug such as sk-word-word-word
    "sk-": re.compile(
        r"(?<![A-Za-z0-9_-])sk-(?=[" + _TOKCH + r"]*\d)(?=[" + _TOKCH + r"]*[A-Za-z])"
        r"(?![a-z]+(?:-[a-z0-9]+){2,}(?![" + _TOKCH + r"]))[" + _TOKCH + r"]{20,}"
    ),
    "ghp_": re.compile(_BOUND + r"ghp_[A-Za-z0-9]{36}(?![A-Za-z0-9])"),
    "github_pat_": re.compile(_BOUND + r"github_pat_[A-Za-z0-9_]{22,}"),
    # id:secret after a line start or a = : " ' ( [ { , or "bot" boundary, not after a word
    "telegram bot token": re.compile(
        r"(?:^[ \t]*|(?<=[=:\"'(\[{,])|(?<=bot))\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])",
        re.M,
    ),
    # token shape: no leading "/", at least one digit, length 20 or more
    "Bearer": re.compile(
        r"(?i)\bbearer[ \t]+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+=-][A-Za-z0-9._~+/=-]{19,}"
    ),
    "Box token": re.compile(
        r"(?i)\bbox[\w .-]{0,20}(?:token|secret)[\"']?[ \t]*[:=][ \t]*[\"']?[A-Za-z0-9]{32}(?![A-Za-z0-9])"
    ),
}

LOGIN_KINDS = ("claude_json", "gh_config", "npmrc", "netrc", "git_credentials", "bashrc", "profile", "zshrc")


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
    out.append(("git_credentials", home / ".git-credentials"))
    out.append(("bashrc", home / ".bashrc"))
    out.append(("profile", home / ".profile"))
    out.append(("zshrc", home / ".zshrc"))
    return out


def _files(root: Path, counts: dict[str, int]):
    """Yield paths under root. Never follow a link out of root."""
    try:
        real_root = root.resolve()
    except OSError:
        counts["skipped_unreadable"] += 1
        return
    if not root.is_dir():
        yield root
        return

    def inside(p: Path) -> bool:
        try:
            p.resolve().relative_to(real_root)
            return True
        except (OSError, ValueError):
            return False

    def on_error(_e: OSError) -> None:
        counts["skipped_unreadable"] += 1

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_error):
        for d in dirnames:
            p = Path(dirpath) / d
            if p.is_symlink() and not inside(p):
                counts["skipped_symlink"] += 1
        for name in filenames:
            p = Path(dirpath) / name
            if p.is_symlink() and not inside(p):
                counts["skipped_symlink"] += 1
                continue
            yield p


def _count(text: str, counts: dict[str, int]) -> bool:
    hit = False
    for name, rx in PATTERNS.items():
        n = sum(1 for _ in rx.finditer(text))
        counts[name] += n
        hit = hit or n > 0
    return hit


def _cache_root(pl_home: Path) -> Path | None:
    """The resolved cache dir, only when it is a real directory strictly inside the home."""
    c = pl_home / "cache"
    try:
        if c.is_symlink() or not c.is_dir():
            return None
        r = c.resolve()
        r.relative_to(pl_home.resolve())
        return None if r == pl_home.resolve() else r
    except (OSError, ValueError):
        return None


def _in_cache(p: Path, cache_root: Path | None) -> bool:
    if cache_root is None:
        return False
    try:
        p.resolve().relative_to(cache_root)
        return True
    except (OSError, ValueError):
        return False


def _scan_file(
    p: Path, counts: dict[str, int], seen: set[tuple[int, int]], cache_root: Path | None = None
) -> None:
    try:
        st = os.stat(p)
        if not stat.S_ISREG(st.st_mode):  # a FIFO or device would block or never end
            counts["skipped_special"] += 1
            return
        if (st.st_dev, st.st_ino) in seen:
            return
        seen.add((st.st_dev, st.st_ino))
        if st.st_size > MAX_BYTES:
            counts["skipped_large"] += 1
            return
        data = p.read_bytes()
    except OSError:
        counts["skipped_unreadable"] += 1
        return
    if b"\0" in data[:8192]:
        counts["skipped_binary"] += 1
        return
    counts["files_scanned"] += 1
    text = data.decode("utf-8", errors="ignore")
    if st.st_nlink == 1 and _in_cache(p, cache_root):  # a saved third-party page copy: counted apart, never a key held
        apart = {name: 0 for name in PATTERNS}
        _count(text, apart)
        counts["cache_matches"] += sum(apart.values())
        return
    _count(text, counts)


SKIP_KEYS = ("skipped_unreadable", "skipped_binary", "skipped_large", "skipped_symlink", "skipped_special")


def scan_roots(home: Path, pl_home: Path, env: dict[str, str] | None = None) -> ScanResult:
    counts: dict[str, int] = {name: 0 for name in PATTERNS}
    for k in ("files_scanned", "cache_matches", "env_vars_scanned", "env_vars_matched", *SKIP_KEYS):
        counts[k] = 0
    for kind in LOGIN_KINDS:
        counts[f"login:{kind}"] = 0
    seen: set[tuple[int, int]] = set()
    cache_root = _cache_root(pl_home)
    targets: list[tuple[Path, Path | None]] = []
    for kind, p in _login_paths(home):
        if p.exists() or p.is_symlink():
            counts[f"login:{kind}"] += 1
            targets.append((p, None))  # a login path never counts as cache
    targets.append((pl_home, cache_root))  # last: the inode dedupe keeps the login classification
    for root, root_cache in targets:
        if not (root.exists() or root.is_symlink()):
            continue
        for f in _files(root, counts):
            _scan_file(f, counts, seen, root_cache)
    for value in (env or {}).values():  # values are matched, never stored or printed
        counts["env_vars_scanned"] += 1
        if _count(value, counts):
            counts["env_vars_matched"] += 1
    found = [n for n in PATTERNS if counts[n] > 0]
    return ScanResult(counts=counts, patterns=found, found=bool(found))


def run() -> ScanResult:
    return scan_roots(Path.home(), pagelog_home(), dict(os.environ))


def main() -> int:
    r = run()
    c = r.counts
    skipped = sum(c[k] for k in SKIP_KEYS)
    n = c["files_scanned"]
    if r.found:
        print("key patterns found: " + ", ".join(f"{p} x{c[p]}" for p in r.patterns))
    elif n == 0:
        print("nothing scanned")
    elif skipped:
        print(f"no known key pattern found in {n} files; {skipped} skipped")
    else:
        print(f"no known key pattern found in {n} files")
    print(f"in saved third-party page copies: {c['cache_matches']}, not keys held by Pagelog")
    present = sum(c[f"login:{k}"] > 0 for k in LOGIN_KINDS)
    print(f"scanned: {n} files in the Pagelog home and {present} of {len(LOGIN_KINDS)} login paths, "
          f"and {c['env_vars_scanned']} environment values ({c['env_vars_matched']} matched)")
    print("login files present: " + ", ".join(f"{k} {c[f'login:{k}']}" for k in LOGIN_KINDS))
    print("skipped: " + ", ".join(f"{k[8:]} {c[k]}" for k in SKIP_KEYS))
    print("This reports this machine only. Other folders are not read.")
    return 0
