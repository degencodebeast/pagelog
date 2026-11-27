"""Private config file <home>/config.toml (outside the repo).

Top level keys: chat_id, day_cap_usd, month_cap_usd, video_url, demo_repo, public_url, trust_fly_client_ip.
Watches are `[[watch]]` tables. Set one field with `watch.<slug>.<field>`.
"""
from __future__ import annotations

import math
import os
import re
import tomllib
from dataclasses import fields
from typing import Any

import tomli_w

from pagelog.core import home
from pagelog.core.interfaces import Config, WatchConfig

_TOP = {"chat_id": str, "video_url": str, "day_cap_usd": float, "month_cap_usd": float,
        "demo_repo": str, "public_url": str, "trust_fly_client_ip": bool}
_WATCH = {f.name: f.type for f in fields(WatchConfig)}
_INT = {"render_wait_ms"}
PUBLIC_URL = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~-]+)*")
REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")


def check_repo(repo: str) -> str:
    if not isinstance(repo, str) or not REPO.fullmatch(repo) or ".." in repo:
        raise ValueError(f"not an owner/repo name: {repo!r}")
    return repo


def check_public_url(url: object) -> str:
    """"" (relative Re-check links) or an https:// base URL with no trailing slash."""
    if not isinstance(url, str) or (url and (len(url) > 200 or not PUBLIC_URL.fullmatch(url))):
        raise ValueError("public_url must start with https:// and be a host (letters, digits, dots, "
                         "dashes; optional :port) with optional /path parts, no trailing slash, "
                         f"no spaces, ?, # or line breaks, at most 200 characters: {url!r}")
    return url


def check_trust_fly_client_ip(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"trust_fly_client_ip must be true or false, not {value!r}")
    return value


def path():
    return home() / "config.toml"


def _raw() -> dict[str, Any]:
    try:
        return tomllib.loads(path().read_text())
    except FileNotFoundError:
        return {}


def load() -> Config:
    raw = _raw()
    watches = []
    for w in raw.get("watch", []):
        kind = w.get("kind", "page")
        if kind not in ("page", "npm"):
            raise ValueError(f"watch {w.get('slug')!r}: kind must be page or npm")
        watches.append(WatchConfig(**{k: v for k, v in w.items() if k in _WATCH}))
    top = {k: raw[k] for k in _TOP if k in raw}
    check_public_url(top.get("public_url", ""))
    check_trust_fly_client_ip(top.get("trust_fly_client_ip", False))
    return Config(watches=tuple(watches), **top)


def public_watches(cfg: Config) -> list[dict[str, Any]]:
    """Watch fields safe to print. The chat id is never part of it."""
    return [{f: getattr(w, f) for f in _WATCH} for w in cfg.watches]


def set_value(key: str, value: str) -> None:
    raw = _raw()
    parts = key.split(".")
    if len(parts) == 1 and key in _TOP:
        if key == "demo_repo":
            try:
                check_repo(value)
            except ValueError:
                raise ValueError(
                    "demo_repo must look like owner/name (a GitHub owner and repository name)"
                ) from None
        if key == "public_url":
            check_public_url(value)
        if key == "trust_fly_client_ip":
            if value not in ("true", "false"):
                raise ValueError(f"trust_fly_client_ip must be true or false, not {value!r}")
            raw[key] = value == "true"
        else:
            raw[key] = _TOP[key](value)
        if _TOP[key] is float and not (math.isfinite(raw[key]) and raw[key] >= 0):
            raise ValueError(f"{key} must be a finite number, 0 or more")
    elif len(parts) == 3 and parts[0] == "watch" and parts[2] in _WATCH:
        _, slug, field = parts
        if field == "kind" and value not in ("page", "npm"):
            raise ValueError("kind must be page or npm")
        watches = raw.setdefault("watch", [])
        entry = next((w for w in watches if w.get("slug") == slug), None)
        if entry is None:
            entry = {"slug": slug}
            watches.append(entry)
        entry[field] = int(value) if field in _INT else value
    else:
        raise ValueError(f"unknown config key: {key}")
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        tomli_w.dump(raw, fh)
    os.replace(tmp, p)
