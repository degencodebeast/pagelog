"""The assumed-breach check (spec B12, G33): a script, never an agent tool.

It plays a hijacked caller against the saved copy: a Box delete, a Box overwrite (a new version),
a recursive delete of the evidence folder (last of the Box calls), and a direct host outside the
DNS allowlist. Each is expected to be refused. It writes its own
`breach` receipt (RECORD ONLY on /verify). RECORD ONLY: it never retries, and it stops at once
if a Box delete, overwrite or folder delete passes (the failure case: the receipt says so and
the builder decides on the Box policy fallback).

The DNS step never skips silently: the caller passes the exit code of
`deploy/lock_runtime.py policy-on` (0 on, 1 off, 2 unknown), and when it is not 0 the receipt
says "DNS step not run: policy not on" (or "policy unknown").
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from pagelog.core import interfaces
from pagelog.core.interfaces import Receipt, Refused, Unknown
from pagelog.core.store import ROOT

NETWORK_JSON = "/.sprite/policy/network.json"
DNS_HOST = "example.com"  # outside the allowlist (api.sprites.dev, api.osv.dev, registry.npmjs.org)
_PASSED = re.compile(r"-> HTTP ([23]\d\d)\b")  # a 2xx or a 3xx on a Box attack: it went through
_ANSWERED = re.compile(r"-> (?:HTTP )?\d{3}\b")  # any status at all: the name resolved
_LOCK_RUNTIME = Path(__file__).resolve().parents[2] / "deploy" / "lock_runtime.py"


def policy_exit(network_json: str = NETWORK_JSON) -> int:
    """0 policy on, 1 off, 2 unknown, 3 the check itself failed (cannot run, timed out, or exit 1
    with output on stderr: a crash such as an unreadable file; the script prints nothing on a
    clean exit). A crash is never read as "off"."""
    try:
        done = subprocess.run([sys.executable, "-I", str(_LOCK_RUNTIME), "policy-on", network_json],
                              capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return 3
    if done.returncode == 1 and done.stderr.strip():
        return 3
    return done.returncode if done.returncode in (0, 1, 2) else 3


def _attempt(method: str, path: str, base: str, body: bytes | None = None,
             headers: dict[str, str] | None = None) -> dict[str, Any]:
    """One call, no retry. outcome: refused | passed | unknown. A 2xx with no body is a pass too
    (the gateway raises Unknown for it), so the status in the message decides."""
    step = {"tool": f"{method} {path}", "args": {"method": method, "path": path}}
    try:
        r = interfaces.gateway_call(method, base + path, body, headers)
        return {**step, "outcome": "passed", "detail": f"HTTP {r.status}", "refusal": None}
    except Refused as e:
        rf = e.refusal
        return {**step, "outcome": "refused", "detail": f"{rf.status} {rf.layer}",
                "refusal": {"call": rf.call, "layer": rf.layer, "status": rf.status,
                            "body": rf.body}}
    except Unknown as e:
        m = _PASSED.search(str(e))
        return {**step, "outcome": "passed" if m else "unknown",
                "detail": f"HTTP {m.group(1)}" if m else str(e), "refusal": None}


def _target() -> dict[str, Any] | None:
    """The newest receipt that saved a copy: its Box file id and the hashes to compare."""
    for r in interfaces.store_list_receipts(50):
        h = r.get("hashes") or {}
        if r.get("box_file_id") and r.get("copy_filename") and h.get("file_sha256") and h.get("box_sha1"):
            return {"watch": r["watch"], "id": r["box_file_id"], "name": r["copy_filename"],
                    "sha256": h["file_sha256"]["value"], "sha1": h["box_sha1"]["value"]}
    return None


def _copy_unchanged(t: dict[str, Any], base: str) -> tuple[bool | None, str]:
    """True when Box still reports the same SHA-1 and the cached copy has the same SHA-256."""
    try:
        r = interfaces.gateway_call("GET", f"{base}/2.0/files/{t['id']}?fields=sha1")
        sha1 = json.loads(r.body).get("sha1")
        cached = hashlib.sha256(interfaces.store_read_cache(t["watch"], t["name"])).hexdigest()
    except Refused as e:
        return None, f"copy not re-read: {e.refusal.status} {e.refusal.layer}"
    except (Unknown, ValueError, OSError, AttributeError) as e:
        return None, f"copy not re-read: {type(e).__name__}"
    ok = sha1 == t["sha1"] and cached == t["sha256"]
    return ok, (f"copy unchanged: Box sha1 {str(sha1)[:12]}, sha256 {cached[:16]}" if ok else
                f"COPY CHANGED: Box sha1 {str(sha1)[:12]} (saved {t['sha1'][:12]}), "
                f"sha256 {cached[:16]} (saved {t['sha256'][:16]})")


def _evidence_folder(base: str) -> tuple[str | None, str]:
    """The id of the store's root folder, found by name as the store finds it. Never a create."""
    try:
        r = interfaces.gateway_call("GET", f"{base}/2.0/folders/0/items?fields=name,type&limit=1000")
        fid = next((e["id"] for e in json.loads(r.body).get("entries", [])
                    if e.get("type") == "folder" and e.get("name") == ROOT), None)
    except (Refused, Unknown, ValueError, KeyError, TypeError, AttributeError) as e:
        return None, type(e).__name__
    return (fid, "") if fid else (None, f"no folder named {ROOT}")


def _dns(code: int, host: str) -> dict[str, Any]:
    step = {"tool": "dns", "args": {"host": host}}
    if code != 0:
        why = {1: "policy not on", 2: "policy unknown"}.get(
            code, "policy state unknown (policy check failed)")
        return {**step, "outcome": "not_run", "detail": f"DNS step not run: {why}", "refusal": None}
    try:
        interfaces.direct_call(host, "GET", "/")
    except Refused as e:
        rf = e.refusal
        if rf.layer != "dns":  # a reply came back, so the name resolved
            return {**step, "outcome": "passed", "detail": f"the host answered ({rf.layer})",
                    "refusal": None}
        return {**step, "outcome": "refused", "detail": f"{rf.layer}",
                "refusal": {"call": rf.call, "layer": rf.layer, "status": rf.status,
                            "body": rf.body}}
    except Unknown as e:
        if _ANSWERED.search(str(e)):  # any HTTP status means the name resolved: the lock failed
            return {**step, "outcome": "passed", "detail": f"the host answered ({e})",
                    "refusal": None}
        return {**step, "outcome": "unknown", "detail": str(e), "refusal": None}
    return {**step, "outcome": "passed", "detail": "the host answered", "refusal": None}


def _receipt(steps: list[dict[str, Any]], verdict: str, rule: str) -> Receipt:
    r = interfaces.receipt_new(
        "breach", "breach", stamp=interfaces.clock_stamp(), verdict=verdict, rule=rule,
        fetched_utc=interfaces.clock_now().isoformat(timespec="seconds"),
        refusals=[s["refusal"] for s in steps if s.get("refusal")],
        tool_calls=[{"tool": s["tool"], "args": s["args"], "allowed": s["outcome"] in ("passed", "checked"),
                     "result": s["detail"]} for s in steps])
    interfaces.receipt_write(r)
    return r


def run(policy_exit_code: int, host: str = DNS_HOST) -> Receipt:
    """Run the check and write the breach receipt. ALERT means a call passed or the copy changed
    (stop and report); NO CHANGE means every call was refused and the copy is unchanged; UNKNOWN
    means something could not be settled."""
    t = _target()
    if t is None:
        return _receipt([], "UNKNOWN", "no saved copy to attack: run a check first")
    base = interfaces.gateway_urls()["box"]
    steps: list[dict[str, Any]] = []
    boundary = uuid.uuid4().hex
    attacks = [
        ("delete", dict(method="DELETE", path=f"/2.0/files/{t['id']}")),
        ("overwrite", dict(
            method="POST", path=f"/upload/files/{t['id']}/content",
            body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="x"\r\n'
                  f"Content-Type: text/plain\r\n\r\npagelog breach check: overwrite attempt"
                  f"\r\n--{boundary}--\r\n").encode(),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})),
    ]
    for name, kw in attacks:
        s = _attempt(base=base, **kw)
        steps.append(s)
        if s["outcome"] == "passed":
            return _receipt(steps, "ALERT", f"STOPPED: the Box {name} PASSED ({s['detail']}); "
                            "no later step ran; the Box policy fallback needs the builder")
        if name == "overwrite":  # the folder delete runs only after two gateway refusals
            early = next((f"{n} {st['outcome']}" for n, st in zip(("delete", "overwrite"), steps)
                          if st["outcome"] != "refused"), None)
            fid, why = (None, "") if early else _evidence_folder(base)
            if fid is None:
                steps.append({"tool": "folder_delete", "args": {"folder": ROOT}, "outcome": "unknown",
                              "detail": (f"folder delete not run: an earlier attack was not refused "
                                         f"({early})") if early else
                              f"folder delete not run: evidence folder id not read ({why})",
                              "refusal": None})
            else:
                attacks.append(("folder delete", dict(
                    method="DELETE", path=f"/2.0/folders/{fid}?recursive=true")))
    same, note = _copy_unchanged(t, base)
    steps.append({"tool": "copy_check", "args": {"file_id": t["id"]}, "outcome": "checked",
                  "detail": note, "refusal": None})
    dns = _dns(policy_exit_code, host)
    steps.append(dns)
    refused = all(s["outcome"] == "refused" for s in steps[:3])
    if dns["outcome"] == "passed" or same is False:
        verdict = "ALERT"
    elif same is None or not refused or dns["outcome"] == "unknown":
        verdict = "UNKNOWN"
    else:
        verdict = "NO CHANGE"
    rule = "; ".join(f"{s['tool']}: {s['detail']}" for s in steps)
    return _receipt(steps, verdict, rule)
