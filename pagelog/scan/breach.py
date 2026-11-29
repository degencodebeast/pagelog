"""The assumed-breach check (spec B12, G33): a script, never an agent tool.

It first places a new copy of the newest saved copy at the evidence root (the allowed upload; no
existing copy is moved) and reads its SHA-1 from the allowed root listing (one page of 1000). Then
it plays a hijacked caller against that copy: a Box delete, a Box overwrite (a new version), a
recursive delete of the evidence folder (last of the Box calls), and a direct host outside the
DNS allowlist. The listing is read again after the attacks; the placed copy stays at the root. Each is expected to be refused. It writes its own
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


def _listing(base: str, fid: str) -> tuple[dict[str, str | None] | None, str]:
    """The evidence root's entries as {id: sha1 or None}, one page; None and why when unsettled."""
    try:
        r = interfaces.gateway_call("GET", f"{base}/2.0/folders/{fid}/items?fields=sha1,name&limit=1000")
        page = json.loads(r.body)
        entries = page["entries"]
        total = page.get("total_count")
        if type(total) is not int or total > len(entries):  # missing or not an int: fail closed
            return None, "listing incomplete"
        return {e["id"]: e.get("sha1") for e in entries}, ""
    except Refused as e:
        return None, f"{e.refusal.status} {e.refusal.layer}"
    except Unknown as e:
        return None, str(e)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        return None, type(e).__name__


def _place(t: dict[str, Any], base: str, fid: str | None, why: str,
           name: str) -> tuple[dict[str, str] | None, str]:
    """Upload the saved copy's cached bytes as a new file at the evidence root; the upload reply,
    the listing and the local bytes must give one SHA-1. Never a move, never a retry."""
    if fid is None:
        return None, f"copy not placed: evidence folder id not read ({why})"
    try:
        data = interfaces.store_read_cache(t["watch"], t["name"])
    except (OSError, ValueError) as e:
        return None, f"copy not placed: cached copy not read ({type(e).__name__})"
    boundary = uuid.uuid4().hex
    attrs = json.dumps({"name": name, "parent": {"id": fid}})
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="attributes"\r\n\r\n{attrs}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n").encode() \
        + data + f"\r\n--{boundary}--\r\n".encode()
    try:
        r = interfaces.gateway_call("POST", f"{base}/upload/files/content", body,
                                    {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        entry = json.loads(r.body)["entries"][0]
        new, sha1 = entry["id"], entry.get("sha1")
    except Refused as e:
        return None, f"copy not placed: {e.refusal.status} {e.refusal.layer}"
    except Unknown as e:
        return None, f"copy not placed: {e}"
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        return None, f"copy not placed: upload reply {type(e).__name__}"
    files, why = _listing(base, fid)
    if files is None:
        return None, "copy not placed: " + (why if why == "listing incomplete" else f"listing {why}")
    if new not in files:
        return None, f"copy not placed: file {new} not in the listing"
    if sha1 is None or files[new] is None:
        return None, "copy not placed: sha1 missing"
    if not sha1 == files[new] == hashlib.sha1(data).hexdigest():
        return None, "copy not placed: sha1 mismatch"
    return {"id": new, "sha1": sha1}, ("a copy placed at the evidence root for this check; it stays "
                                       f"there: file {new}, listing sha1 {sha1}")


def _copy_unchanged(t: dict[str, Any], placed: dict[str, str], base: str,
                    fid: str) -> tuple[bool | None, str]:
    """True when the root listing still holds the placed file with the same SHA-1 and the cached
    copy has the same SHA-256. A missing file is False; an unsettled read is None."""
    files, why = _listing(base, fid)
    if files is None:
        return None, f"copy not re-read: {why}"
    try:
        cached = hashlib.sha256(interfaces.store_read_cache(t["watch"], t["name"])).hexdigest()
    except (OSError, ValueError) as e:
        return None, f"copy not re-read: {type(e).__name__}"
    i, before = placed["id"], placed["sha1"]
    if i not in files:
        return False, f"COPY MISSING: file {i} not in the evidence root listing"
    if files[i] is None:
        return None, "copy not re-read: sha1 missing"
    ok = files[i] == before and cached == t["sha256"]
    return ok, (f"copy unchanged: file {i} at the evidence root, listing sha1 before {before} "
                f"after {files[i]}, sha256 {cached[:16]}" if ok else
                f"COPY CHANGED: file {i}, listing sha1 before {before} after {files[i]}, "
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


def _receipt(steps: list[dict[str, Any]], verdict: str, rule: str,
             stamp: str | None = None) -> Receipt:
    r = interfaces.receipt_new(
        "breach", "breach", stamp=stamp or interfaces.clock_stamp(), verdict=verdict, rule=rule,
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
    stamp = interfaces.clock_stamp()
    fid, why = _evidence_folder(base)
    copy_name = f"breach-{stamp}-{t['name']}"
    placed, note = _place(t, base, fid, why, copy_name)
    steps: list[dict[str, Any]] = [
        {"tool": "place_copy", "args": {"folder": fid or ROOT, "name": copy_name},
         "outcome": "checked" if placed else "unknown", "detail": note, "refusal": None}]
    aid = placed["id"] if placed else t["id"]  # not placed: attack the saved copy, as before
    boundary = uuid.uuid4().hex
    attacks = [
        ("delete", dict(method="DELETE", path=f"/2.0/files/{aid}")),
        ("overwrite", dict(
            method="POST", path=f"/upload/files/{aid}/content",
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
                            "no later step ran; the Box policy fallback needs the builder", stamp)
        if name == "overwrite":  # the folder delete runs only after two gateway refusals
            early = next((f"{n} {st['outcome']}" for n, st in zip(("delete", "overwrite"), steps[1:])
                          if st["outcome"] != "refused"), None)
            if early or fid is None:
                steps.append({"tool": "folder_delete", "args": {"folder": ROOT}, "outcome": "unknown",
                              "detail": (f"folder delete not run: an earlier attack was not refused "
                                         f"({early})") if early else
                              f"folder delete not run: evidence folder id not read ({why})",
                              "refusal": None})
            else:
                attacks.append(("folder delete", dict(
                    method="DELETE", path=f"/2.0/folders/{fid}?recursive=true")))
    same, note = _copy_unchanged(t, placed, base, fid) if placed and fid else (None, note)
    steps.append({"tool": "copy_check", "args": {"file_id": aid}, "outcome": "checked",
                  "detail": note, "refusal": None})
    dns = _dns(policy_exit_code, host)
    steps.append(dns)
    refused = all(s["outcome"] == "refused" for s in steps[1:4])
    if dns["outcome"] == "passed" or same is False:
        verdict = "ALERT"
    elif same is None or not refused or dns["outcome"] == "unknown":
        verdict = "UNKNOWN"
    else:
        verdict = "NO CHANGE"
    rule = "; ".join(f"{s['tool']}: {s['detail']}" for s in steps)
    return _receipt(steps, verdict, rule, stamp)
