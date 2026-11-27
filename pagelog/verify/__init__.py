"""The re-check: a pure function of the copy, the previous copy and the receipt (seam S8).

Never calls a model and never touches the network, except `from_url`, whose fetch can be
replaced. The watch rules are reached only through `core.interfaces`.
"""
from pagelog.verify.recheck import from_url, from_url_with, main, recheck

__all__ = ["from_url", "from_url_with", "main", "recheck"]
