"""Evidence store: Box (off-Sprite record) plus the Sprite cache (what `verify` and `/` read).

Box layout: pagelog-evidence/<watch>/<name>. Cache layout: <home>/cache/<watch>/<name>.
Box is written and checked first; the cache gets the same bytes only after the SHA-1 matches.
Box is never read back.
"""
import hashlib
import json
import os
import re
import uuid
from typing import Protocol

from pagelog.core import gateway, home
from pagelog.core.interfaces import (CopyKind, NotVerified, Receipt, SavedCopy, SavedReceipt,
                                     Unknown)

ROOT = "pagelog-evidence"
COPY_SUFFIX = {"page": ".copy.md", "npm": ".copy.json", "release_page": ".release-page.md"}
CONTENT_TYPE = {".md": "text/markdown", ".json": "application/json"}
_SLUG = re.compile(r"[a-z0-9-]+")
_STAMP = re.compile(r"\d{8}T\d{6}Z")
_NAME = re.compile(r"\d{8}T\d{6}Z(\.copy\.md|\.copy\.json|\.release-page\.md|\.json|\.md)")


def slug(name: str) -> str:
    """`@u/p` becomes `u-p`. No `/` ever reaches Box."""
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not _SLUG.fullmatch(s):
        raise ValueError(f"cannot make a watch slug from {name!r}")
    return s


def _stamp(stamp: str) -> str:
    if not _STAMP.fullmatch(stamp):
        raise ValueError(f"bad stamp {stamp!r}")
    return stamp


class Box(Protocol):
    def upload(self, watch: str, name: str, data: bytes, content_type: str) -> dict:
        """Store one new file; return {"id", "sha1"} as Box reports them."""


class GatewayBox:
    """Box through the connector list: list/create folders, upload one new file."""

    def __init__(self) -> None:
        self.base = gateway.urls()["box"]
        self._folders: dict[tuple[str, str], str] = {}

    def _folder(self, parent: str, name: str) -> str:
        key = (parent, name)
        if key not in self._folders:
            try:
                listing = gateway.call_json(
                    "GET", f"{self.base}/2.0/folders/{parent}/items?fields=name,type&limit=1000")
                found = next((e["id"] for e in listing.get("entries", [])
                              if e.get("type") == "folder" and e.get("name") == name), None)
                self._folders[key] = found or gateway.call_json(
                    "POST", f"{self.base}/2.0/folders",
                    {"name": name, "parent": {"id": parent}})["id"]
            except (KeyError, TypeError, AttributeError) as e:
                raise Unknown("Box folder reply has an unexpected shape (no retry)") from e
        return self._folders[key]

    def upload(self, watch: str, name: str, data: bytes, content_type: str) -> dict:
        fid = self._folder(self._folder("0", ROOT), watch)
        boundary = uuid.uuid4().hex
        attrs = json.dumps({"name": name, "parent": {"id": fid}})
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="attributes"\r\n\r\n{attrs}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n").encode() \
               + data + f"\r\n--{boundary}--\r\n".encode()
        r = gateway.call("POST", f"{self.base}/upload/files/content", body,
                         {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            entry = json.loads(r.body)["entries"][0]
            return {"id": entry["id"], "sha1": entry.get("sha1")}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            raise Unknown("Box upload reply has an unexpected shape (no retry)") from e


class MemoryBox:
    """In-memory Box for tests (seam S2). `corrupt` makes it report a wrong SHA-1."""

    def __init__(self, corrupt: bool = False) -> None:
        self.files: dict[str, bytes] = {}
        self.corrupt = corrupt

    def upload(self, watch: str, name: str, data: bytes, content_type: str) -> dict:
        path = f"{ROOT}/{watch}/{name}"
        if path in self.files:
            raise Unknown(f"Box already holds {path}: 409, no overwrite (no retry)")
        self.files[path] = data
        sha1 = hashlib.sha1(data + (b"x" if self.corrupt else b"")).hexdigest()
        return {"id": str(len(self.files)), "sha1": sha1}


BOX: Box | None = None  # tests set a MemoryBox


def _box() -> Box:
    global BOX
    if BOX is None:
        BOX = GatewayBox()
    return BOX


def cache_dir(watch: str) -> "os.PathLike[str]":
    return home() / "cache" / watch


def _put(watch: str, name: str, data: bytes) -> tuple[dict, str, str]:
    """Upload to Box, check SHA-1, then write the cache atomically."""
    watch = slug(watch)
    if not _NAME.fullmatch(name):
        raise ValueError(f"bad file name {name!r}")
    ext = os.path.splitext(name)[1]
    f = _box().upload(watch, name, data, CONTENT_TYPE[ext])
    local = hashlib.sha1(data).hexdigest()
    if f.get("sha1") != local:
        raise NotVerified(f"Box SHA-1 {f.get('sha1')} differs from local {local} for {name}: not verified")
    d = cache_dir(watch)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{name}.{uuid.uuid4().hex}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, d / name)
    return f, f"{ROOT}/{watch}/{name}", str(d / name)


def save_copy(watch: str, stamp: str, kind: CopyKind, data: bytes) -> SavedCopy:
    name = f"{_stamp(stamp)}{COPY_SUFFIX[kind]}"
    f, box_path, cache_path = _put(watch, name, data)
    return SavedCopy(name, box_path, f["id"], f["sha1"], hashlib.sha256(data).hexdigest(), cache_path)


def save_receipt(watch: str, stamp: str, data: bytes) -> SavedReceipt:
    name = f"{_stamp(stamp)}.json"
    f, box_path, cache_path = _put(watch, name, data)
    return SavedReceipt(f"{slug(watch)}/{stamp}", name, box_path, f["id"],
                        hashlib.sha256(data).hexdigest(), cache_path)


def read_cache(watch: str, name: str) -> bytes:
    if not _NAME.fullmatch(name):
        raise ValueError(f"bad file name {name!r}")
    return (cache_dir(slug(watch)) / name).read_bytes()


def latest_copy(watch: str, kind: CopyKind) -> tuple[str, bytes] | None:
    d = cache_dir(slug(watch))
    names = sorted(p.name for p in d.glob(f"*{COPY_SUFFIX[kind]}")) if d.is_dir() else []
    return (names[-1], (d / names[-1]).read_bytes()) if names else None


def list_receipts(limit: int) -> list[Receipt]:
    from pagelog.core import receipt
    if limit <= 0:
        return []
    root = home() / "cache"
    files = sorted(root.glob("*/*.json"), key=lambda p: (p.stem, p.parent.name), reverse=True) \
        if root.is_dir() else []
    out: list[Receipt] = []
    for p in files:
        if p.name.endswith(".copy.json"):
            continue
        out.append(receipt.load(p.read_bytes()))
        if len(out) >= limit:
            break
    return out
