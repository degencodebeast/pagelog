"""Pure cost helpers shared by modules. No I/O, no ledger."""
from __future__ import annotations

import math
from typing import Any

# Apify web-fetch list prices (USD per charged event).
APIFY_PRICE = {"actor-start": 0.00005, "apify-actor-start": 0.00005, "fetch": 0.0015}


def valid_cost(x: Any) -> float | None:
    """A reported cost is a finite number of 0 or more. NaN, inf, a negative number, a string
    and a bool (True is not a cost) count as not reported."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        f = float(x)  # a huge int raises OverflowError
    except (OverflowError, TypeError, ValueError):
        return None
    return f + 0.0 if math.isfinite(f) and f >= 0 else None  # + 0.0 turns -0.0 into 0.0


def valid_count(x: Any) -> int | None:
    """A charged-event count is an int (not a bool) of 0 or more; anything else is not reported."""
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else None


def apify_run_cost(run: dict[str, Any], cap: float) -> float | None:
    """USD from charged events times list price; None when an event has no price, a count is
    not an int of 0 or more, or the cost is above `cap` (the run's own
    maxTotalChargeUsd: a correct Apify reply cannot pass it). A cost exactly at the cap is kept."""
    counts = run.get("chargedEventCounts")
    if counts is None:
        counts = {}
    if not isinstance(counts, dict):
        return None
    total = 0.0
    for name, count in counts.items():
        if name not in APIFY_PRICE or valid_count(count) is None \
                or valid_cost(count) is None:  # valid_cost: a 400-digit int cannot become a float
            return None
        total += APIFY_PRICE[name] * count
    cost = valid_cost(round(total, 8))
    return None if cost is None or cost > cap else cost
