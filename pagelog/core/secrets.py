"""Secret hashes (SHA-256 only) in <home>/secrets.toml. No secret value is ever stored."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import tomllib

import tomli_w

from pagelog.core import home

_HEX = re.compile(r"[0-9a-fA-F]{64}")
_NAME = re.compile(r"[a-z0-9_-]{1,64}")


def _path():
    return home() / "secrets.toml"


def _hashes() -> dict[str, str]:
    try:
        return tomllib.loads(_path().read_text()).get("hashes", {})
    except FileNotFoundError:
        return {}


def check(name: str, presented: str) -> bool:
    stored = _hashes().get(name)
    if not stored or not presented:
        return False
    digest = hashlib.sha256(presented.encode()).hexdigest()
    return hmac.compare_digest(digest, stored)


def set_hash(name: str, sha256_hex: str) -> None:
    """Raises ValueError for a bad name or anything but 64 hex characters."""
    if not _NAME.fullmatch(name):
        raise ValueError("bad secret name")
    if not _HEX.fullmatch(sha256_hex):
        raise ValueError("not a SHA-256 hex digest")
    hashes = _hashes()
    hashes[name] = sha256_hex.lower()
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        tomli_w.dump({"hashes": hashes}, fh)
    os.replace(tmp, p)
