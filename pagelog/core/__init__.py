"""Shared contracts for every Pagelog module."""
import os
from pathlib import Path

DEFAULT_HOME = "/home/sprite/pagelog"


def home() -> Path:
    """Folder that holds cache/, cards/, ledger.jsonl, config.toml, secrets.toml.

    The environment variable PAGELOG_HOME overrides the Sprite default (tests use it).
    """
    return Path(os.environ.get("PAGELOG_HOME") or DEFAULT_HOME)
