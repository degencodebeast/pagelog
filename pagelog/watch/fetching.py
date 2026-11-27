"""Fetch one page through Apify web-fetch (spec 6, Fetch). No retry; every odd result is UNKNOWN."""
from __future__ import annotations

import math
from typing import Any

from pagelog.core import gateway, ledger
from pagelog.core.interfaces import Refused, Unknown, WatchConfig

# Apify web-fetch list prices (USD per charged event).
APIFY_PRICE = {"actor-start": 0.00005, "apify-actor-start": 0.00005, "fetch": 0.0015}
HOLD_USD = 0.002          # spec: a page fetch is priced at USD 0.002 until the build confirms
MAX_CHARGE_USD = 0.05     # `maxTotalChargeUsd`
MIN_BODY_CHARS = 1        # non-space characters; a shorter body is UNKNOWN (builder may raise it)
FINAL = ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")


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


def run_cost(run: dict[str, Any]) -> float | None:
    """USD from charged events times list price; None when an event has no price or a count is
    not a finite number of 0 or more."""
    total = 0.0
    for name, count in (run.get("chargedEventCounts") or {}).items():
        if name not in APIFY_PRICE or valid_cost(count) is None:
            return None
        total += APIFY_PRICE[name] * count
    return valid_cost(round(total, 8))


def fetch(watch: WatchConfig) -> dict[str, Any]:
    """Result keys: ok, body, status, loaded_url, run_id, dataset_id, cost_usd, reason, refusal.

    `BudgetExhausted` from the hold is not caught: the caller stops the job."""
    out: dict[str, Any] = {"ok": False, "body": None, "status": None, "loaded_url": None,
                           "run_id": None, "dataset_id": None, "cost_usd": None,
                           "reason": None, "refusal": None}
    hold = ledger.reserve(HOLD_USD, f"apify fetch {watch.slug}")
    actual: float | None = None
    try:
        base = gateway.urls()["apify"]
        render = watch.render_wait_ms > 0
        payload: dict[str, Any] = {"url": watch.url, "formats": ["markdown"]}
        if render:
            payload["wait"] = watch.render_wait_ms
        run = gateway.call_json(
            "POST", f"{base}/v2/actors/apify~web-fetch/runs?waitForFinish={180 if render else 150}"
                    f"&maxTotalChargeUsd={MAX_CHARGE_USD}&memory=256", payload)["data"]
        out["run_id"], out["dataset_id"] = run.get("id"), run.get("defaultDatasetId")
        ledger.append({"event": "fetch_run", "watch": watch.slug,
                       "run_id": out["run_id"], "dataset_id": out["dataset_id"],
                       "status": run.get("status")})
        if run.get("status") in FINAL:
            actual = run_cost(run)
        if run.get("status") != "SUCCEEDED":
            out["reason"] = f"Apify run status {run.get('status')}"
            if run.get("status") not in FINAL:
                ledger.append({"event": "fetch_pending", "watch": watch.slug,
                               "run_id": out["run_id"], "dataset_id": out["dataset_id"],
                               "what": "run not final; one later dataset read"})
            return out
        items = gateway.call_json("GET", f"{base}/v2/datasets/{out['dataset_id']}/items")
        item = items[0]
        body = item.get("markdown") or ""
        status = (item.get("fetch") or {}).get("httpStatusCode")
        out.update(status=status, loaded_url=(item.get("fetch") or {}).get("loadedUrl"))
        if not isinstance(status, int):
            out["reason"] = f"fetch status missing ({status!r})"
        elif not 200 <= status < 300:
            out["reason"] = f"fetch status {status}, body {len(body.strip())} chars"
        elif len(body.strip()) < MIN_BODY_CHARS:
            out["reason"] = f"fetch status {status} with a body of {len(body.strip())} chars"
        else:
            out.update(ok=True, body=body)
    except Refused as e:
        out["refusal"], out["reason"] = e.refusal, f"refused at {e.refusal.layer}"
    except Unknown as e:
        out["reason"] = str(e)
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        out["reason"] = f"Apify reply has an unexpected shape ({type(e).__name__})"
    finally:
        ledger.settle(hold, actual)  # None keeps the held amount: a failed check still counts
        out["cost_usd"] = HOLD_USD if actual is None else actual
    return out
