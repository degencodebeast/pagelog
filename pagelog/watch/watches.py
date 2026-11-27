"""Watch list commands: add, list, remove (Q-07-1). The chat id is never read or printed."""
from __future__ import annotations

import os
from dataclasses import fields
from typing import Any

import tomli_w

from pagelog.core import config, store
from pagelog.core.interfaces import WatchConfig


def add(watch: WatchConfig) -> None:
    if store.slug(watch.slug) != watch.slug:
        raise ValueError(f"watch slug must be [a-z0-9-]+, got {watch.slug!r}")
    if any(w.slug == watch.slug for w in config.load().watches):
        raise ValueError(f"watch {watch.slug!r} exists")
    config.set_value(f"watch.{watch.slug}.slug", watch.slug)  # creates the entry
    defaults = WatchConfig(slug=watch.slug)
    for f in fields(WatchConfig):
        value = getattr(watch, f.name)
        if f.name != "slug" and value != getattr(defaults, f.name):
            config.set_value(f"watch.{watch.slug}.{f.name}", str(value))


def list_watches() -> list[dict[str, Any]]:
    return config.public_watches(config.load())


def remove(watch_id: str) -> None:
    raw = config._raw()
    kept = [w for w in raw.get("watch", []) if w.get("slug") != watch_id]
    if len(kept) == len(raw.get("watch", [])):
        raise ValueError(f"no watch {watch_id!r}")
    raw["watch"] = kept
    p = config.path()
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        tomli_w.dump(raw, fh)
    os.replace(tmp, p)
