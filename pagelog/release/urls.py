"""S11: URLs that code builds from an npm record. The agent never supplies a URL (G20).

Only a plain public GitHub repository counts. Anything else (another host, ssh, a file or
javascript scheme, credentials, a port, `..`, a query or fragment, any non-ASCII character)
gives no repository, so only the npm package page is allowed.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")
_NPM_NAME = re.compile(r"(?:@[a-z0-9~][a-z0-9-._~]*/)?[a-z0-9~][a-z0-9-._~]*")  # no leading "-": it would be an npm option
_SHORT = re.compile(r"(?:github:)?([^/:@\s]+)/([^/:@\s]+)")


def _pair(owner: str, repo: str) -> str | None:
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not (_OWNER.fullmatch(owner) and _REPO.fullmatch(repo)) or ".." in repo:
        return None
    return f"{owner}/{repo}"


def repo_of(doc: dict[str, Any]) -> str | None:
    """`owner/repo` on github.com, or None."""
    raw = doc.get("repository")
    if isinstance(raw, dict):
        raw = raw.get("url")
    if not isinstance(raw, str) or not raw.isascii() or not raw.isprintable() or " " in raw:
        return None
    m = _SHORT.fullmatch(raw)
    if m and "." not in m.group(1):
        return _pair(m.group(1), m.group(2))
    u = raw[4:] if raw.startswith("git+") else raw
    try:
        parts = urlsplit(u)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("https", "git") or parts.hostname != "github.com" \
            or parts.netloc != "github.com" or port or parts.query or parts.fragment:
        return None
    segs = parts.path.strip("/").split("/") if parts.path.strip("/") else []
    if len(segs) != 2 or parts.path.startswith("//"):
        return None
    return _pair(*segs)


def package_name_ok(name: str) -> bool:
    return isinstance(name, str) and len(name) <= 214 and bool(_NPM_NAME.fullmatch(name))


def release_page_urls(doc: dict[str, Any]) -> list[str]:
    """The allowed list for `release_page`, best first. The repository comes from the previous
    version's manifest, as for the tag rule: the release under check is the attacker's input."""
    from pagelog.release import rules
    out = []
    versions = doc.get("versions") if isinstance(doc.get("versions"), dict) else {}
    target = rules.target(doc) if versions else None
    prev = rules.previous(doc, target) if target else None
    repo = repo_of(versions[prev]) if prev else None
    if repo:
        out.append(f"https://github.com/{repo}/releases")
    name = doc.get("name")
    if package_name_ok(name):
        out.append(f"https://www.npmjs.com/package/{name}")
    return out
