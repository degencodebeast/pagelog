"""Receipt v3, and readers for v1 to v3. A stored receipt is never rewritten."""
import json
import re
from typing import Any

from pagelog.core import clock, rules, store
from pagelog.core.interfaces import Receipt, ReceiptKind, SavedCopy, SavedReceipt

VERSION = 3
KINDS = ("page", "package", "unknown", "breach", "approve")
NO_COPY_KINDS = ("unknown", "breach", "approve")
VERDICTS = ("ALERT", "REVIEW", "IGNORED", "NO CHANGE", "UNKNOWN", "FIRST COPY")
# Fields that have no value when there is no copy (spec 5.1). `alert` is null for breach and
# approve. An `unknown` receipt keeps the alert's message id and date, with prefix and
# prefix_of null, because an UNKNOWN alert is still sent (TC50).
COPY_FIELDS = ("copy_filename", "hashes", "box_path", "box_file_id", "file_bytes",
               "previous", "diff", "score")


def _defaults() -> Receipt:
    return {
        "version": VERSION, "kind": None, "id": None, "watch": None, "stamp": None,
        "page": None, "fetched_utc": None, "rules_version": rules.VERSION,
        "verdict": None, "rule": None, "score": None,
        "cost": {"items": [], "total": 0.0},
        "previous": None, "diff": None, "alert": None,
        "refusals": [], "tool_calls": [], "key_scan": None, "render": None,
        "region_note": None, "package": None, "injection_flags": [], "tags": None,
        "replay": False, "copy_filename": None, "hashes": None,
        "box_path": None, "box_file_id": None, "file_bytes": None,
        "fetch": None, "apify_run": None, "apify_dataset": None,
    }


def new(kind: ReceiptKind, watch: str, **fields: Any) -> Receipt:
    stamp = fields.pop("stamp", None) or clock.stamp()
    r = _defaults()
    unknown = set(fields) - set(r)
    if unknown:
        raise TypeError(f"unknown receipt fields: {sorted(unknown)}")
    watch = store.slug(watch)
    r.update(fields, kind=kind, watch=watch, stamp=stamp, id=f"{watch}/{stamp}")
    return r


def hash_block(saved: SavedCopy, body_sha256: str | None) -> dict[str, Any]:
    """Each hash names the bytes it covers (v2 rule). The file hash is what a judge's
    `shasum` of the download gives."""
    block = {
        "file_sha256": {"algo": "sha256", "of": "file", "value": saved.file_sha256,
                        "covers": f"whole {saved.name} as stored in Box"},
        "box_sha1": {"algo": "sha1", "of": "file", "value": saved.box_sha1,
                     "matches_local": True,
                     "covers": f"whole {saved.name}, computed by Box on upload"},
    }
    if body_sha256 is not None:
        block["body_sha256"] = {"algo": "sha256", "of": "body", "value": body_sha256,
                                "covers": "page body only, no header"}
    return block


def validate(r: Receipt) -> None:
    if r.get("kind") not in KINDS:
        raise ValueError(f"receipt kind {r.get('kind')!r} not in {KINDS}")
    if r.get("verdict") is not None and r["verdict"] not in VERDICTS:
        raise ValueError(f"verdict {r['verdict']!r} not in {VERDICTS}")
    if r["kind"] in NO_COPY_KINDS:
        filled = [k for k in COPY_FIELDS if r.get(k) is not None]
        alert = r.get("alert")
        if alert and r["kind"] != "unknown":
            filled.append("alert")
        elif alert and (alert.get("prefix") is not None or alert.get("prefix_of") is not None):
            filled.append("alert.prefix")
        if filled:
            raise ValueError(f"{r['kind']} receipt has no copy; these fields must be null: {filled}")
    alert = r.get("alert")
    if alert and r["kind"] in ("page", "package"):
        # TC15: a sent alert for a check with a copy carries the first 16 hex of file_sha256.
        prefix = alert.get("prefix")
        file_hash = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
        if alert.get("prefix_of") != "file_sha256":
            raise ValueError("alert needs prefix_of file_sha256")
        if not (isinstance(prefix, str) and re.fullmatch(r"[0-9a-f]{16}", prefix)):
            raise ValueError("alert prefix must be 16 hex characters")
        if file_hash is None or prefix != file_hash[:16]:
            raise ValueError("alert prefix must equal the first 16 hex of hashes.file_sha256")


def load(source: bytes | str | dict[str, Any]) -> Receipt:
    """Return the v3 shape of a v1, v2 or v3 receipt. Reads only."""
    raw = json.loads(source) if isinstance(source, (bytes, str)) else source
    r = _defaults()
    r.update(raw)
    version = raw.get("version") or 1
    if version > VERSION:
        raise ValueError(f"receipt version {version} is newer than this reader ({VERSION})")
    r["version"] = version
    if version >= 3:
        return r
    # v1 and v2: `slug` names the watch, kind was "pagelog-receipt", copies were `<UTC>.md`.
    r["kind"] = "page"
    r["watch"] = raw.get("slug")
    path = raw.get("box_path") or ""
    r["copy_filename"] = path.rsplit("/", 1)[-1] or None
    r["stamp"] = r["copy_filename"].split(".", 1)[0] if r["copy_filename"] else None
    if r["watch"] and r["stamp"]:
        r["id"] = f"{r['watch']}/{r['stamp']}"
    if r["hashes"] is None:
        flat = {"body_sha256": ("sha256", "body"), "file_sha256": ("sha256", "file"),
                "box_sha1": ("sha1", "file")}
        found = {k: {"algo": a, "of": of, "value": raw[k]} for k, (a, of) in flat.items()
                 if isinstance(raw.get(k), str)}
        r["hashes"] = found or None
    return r


def to_bytes(r: Receipt) -> bytes:
    return (json.dumps(r, indent=2, sort_keys=True) + "\n").encode()


def write(receipt: Receipt) -> SavedReceipt:
    from pagelog.core import ledger, store
    validate(receipt)
    saved = store.save_receipt(receipt["watch"], receipt["stamp"], to_bytes(receipt))
    ledger.append({"event": "receipt", "id": receipt["id"], "kind": receipt["kind"],
                   "verdict": receipt["verdict"],
                   "receipt_sha256": saved.receipt_sha256, "cost_usd": receipt["cost"]["total"]})
    return saved
