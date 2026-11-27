"""The page loop: the functions `core.interfaces` forwards to."""
from pagelog.watch.fetching import fetch
from pagelog.watch.job import check, verdict
from pagelog.watch.scoring import score
from pagelog.watch.text import clean, diff
from pagelog.watch.watches import add, list_watches, remove

__all__ = ["add", "check", "clean", "diff", "fetch", "list_watches", "remove", "score", "verdict"]
