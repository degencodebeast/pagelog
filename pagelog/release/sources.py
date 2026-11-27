"""Read calls of the release flow. Every call goes through `core.gateway` (Apify, GitHub) or
`core.direct` (api.osv.dev). No retry; a refusal or an odd result raises, and the caller
records it."""
from __future__ import annotations

import base64
import json
from typing import Any

from pagelog.core import direct
from pagelog.core import interfaces as I
from pagelog.core.interfaces import Unknown

APIFY_USD = 0.002          # the hold for one web-fetch run; the real cost is read after the run
MAX_CHARGE_USD = 0.05
FINAL = ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")   # Apify run states that are final
OSV_HOST = "api.osv.dev"
OSV_MAX_BYTES = 200_000
OSV_TIMEOUT = 10


def check_repo(repo: str) -> str:
    """The one owner/name rule, from `core.config` (Q-05h-2)."""
    return I.config_check_repo(repo)


def _json(body: bytes, what: str) -> Any:
    try:
        return json.loads(body)
    except ValueError as e:
        raise Unknown(f"{what}: reply is not JSON (no retry)") from e


def billed(cost: dict[str, Any]) -> float:
    """The real cost of a run, or the hold when the cost is missing or bad (spec 5.1)."""
    return APIFY_USD if cost.get("usd") is None else cost["usd"]


def apify(url: str, fmt: str, cost: dict[str, Any] | None = None,
          cap: float = MAX_CHARGE_USD) -> dict[str, Any]:
    """One Apify web-fetch run. `fmt` is "raw" (npm records, byte-identical) or "markdown".
    Returns {"body", "run_id", "dataset_id"}. When the run is final, `cost["usd"]` gets its real
    cost from the charged events (None when an event or count is not valid, or it is above `cap`,
    the run's own maxTotalChargeUsd)."""
    cost = {} if cost is None else cost
    base = I.gateway_urls()["apify"]
    run = _json(I.gateway_call(
        "POST", f"{base}/v2/actors/apify~web-fetch/runs?waitForFinish=150"
                f"&maxTotalChargeUsd={cap}&memory=256",
        json.dumps({"url": url, "formats": [fmt]}).encode(),
        {"Content-Type": "application/json"}).body, "Apify run")
    try:
        data = run["data"]
        run_id, dataset = data.get("id"), data.get("defaultDatasetId")
        if data.get("status") in FINAL:  # no event counts at all is a missing cost, not 0
            counts = data.get("chargedEventCounts")
            cost["usd"] = I.apify_run_cost(data, cap) \
                if isinstance(counts, dict) and counts else None
        if data.get("status") != "SUCCEEDED":
            raise Unknown(f"Apify run status {data.get('status')} (no retry)")
        items = _json(I.gateway_call("GET", f"{base}/v2/datasets/{dataset}/items").body,
                      "Apify dataset")
        item = items[0]
        status = (item.get("fetch") or {}).get("httpStatusCode")
        body = item.get(fmt) or ""
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise Unknown("Apify reply has an unexpected shape (no retry)") from e
    if status is not None and not (isinstance(status, int) and 200 <= status < 300):
        raise Unknown(f"fetch status {status} (no retry)")
    if not body.strip():
        raise Unknown("empty body (no retry)")
    return {"body": body, "run_id": run_id, "dataset_id": dataset}


def github(path: str, payload: dict[str, Any] | None = None) -> Any:
    base = I.gateway_urls()["github"]
    if payload is None:
        r = I.gateway_call("GET", f"{base}{path}")
    else:
        r = I.gateway_call("POST", f"{base}{path}", json.dumps(payload).encode(),
                           {"Content-Type": "application/json"})
    return _json(r.body, f"GitHub {path}")


class TooManyTags(Unknown):
    """The tag list is longer than the cap (TC86): unknown, no retry."""


def tags_read(repo: str) -> tuple[list[str], int]:
    """TC11 code step, TC86 paging: `GET /repos/<owner>/<repo>/tags?per_page=100&page=N`
    until a page has fewer than 100 entries. Returns (names, pages read). More than 2000
    tags (page 21 not empty): raises TooManyTags. A failed page: no partial list."""
    repo, names, page = check_repo(repo), [], 0
    while True:
        page += 1
        got = github(f"/repos/{repo}/tags?per_page=100&page={page}")
        if not isinstance(got, list):
            raise Unknown("GitHub tags reply has an unexpected shape (no retry)")
        if page == 21 and got:
            raise TooManyTags("too many tags (more than 2000) (no retry)")
        try:
            names += [t["name"] for t in got if isinstance(t["name"], str)]
        except (KeyError, TypeError) as e:
            raise Unknown("GitHub tags reply has an unexpected shape (no retry)") from e
        if len(got) < 100:
            return names, page


def tags(repo: str) -> list[str]:
    """The tag names of `tags_read` (the agent's tag tool)."""
    return tags_read(repo)[0]


def repo_files(repo: str, paths: tuple[str, ...]) -> dict[str, Any]:
    """Files at the head of `main` through the git data API (G19 reads).
    Returns {"base_sha", "base_tree", "files": {path: text}}."""
    repo = check_repo(repo)
    try:
        sha = github(f"/repos/{repo}/git/ref/heads/main")["object"]["sha"]
        tree = github(f"/repos/{repo}/git/commits/{sha}")["tree"]["sha"]
        entries = {e["path"]: e["sha"] for e in github(f"/repos/{repo}/git/trees/{tree}")["tree"]
                   if e.get("type") == "blob"}
        files = {}
        for p in paths:
            if p in entries:
                blob = github(f"/repos/{repo}/git/blobs/{entries[p]}")
                files[p] = base64.b64decode(blob["content"]).decode()
    except (KeyError, TypeError, ValueError) as e:
        raise Unknown("GitHub git data reply has an unexpected shape (no retry)") from e
    return {"base_sha": sha, "base_tree": tree, "files": files}


def osv(package: str, version: str) -> list[dict[str, Any]]:
    """TC3: `POST https://api.osv.dev/v1/query`, body built by code from name and version only."""
    body = json.dumps({"package": {"name": package, "ecosystem": "npm"},
                       "version": version}).encode()
    r = direct.call(OSV_HOST, "POST", "/v1/query", body,
                    {"Content-Type": "application/json"}, timeout=OSV_TIMEOUT)
    if len(r.body) > OSV_MAX_BYTES:
        raise Unknown(f"OSV reply over {OSV_MAX_BYTES} bytes (no retry)")
    vulns = _json(r.body, "OSV").get("vulns") or []
    return [{"id": v.get("id"), "summary": (v.get("summary") or "")[:200],
             "url": f"https://osv.dev/vulnerability/{v.get('id')}"}
            for v in vulns[:5] if isinstance(v, dict) and v.get("id")]
