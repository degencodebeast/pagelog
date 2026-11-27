import hashlib
import json

import pytest

from pagelog.core import interfaces as I

SEP = "-->\n\n"
OLD = "# Pricing\nFree grants: 400000 GB-s per month\n"
NEW = "# Pricing\nFree grants: 300000 GB-s per month\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_copy(body: str, url: str = "https://example.test/pricing", section_start: str | None = None) -> bytes:
    head = f"source: {url}\nfetched_utc: 2026-11-27T05:00:00+00:00\nfetch_status: 200\n"
    if section_start is not None:
        head += f"section_start: {json.dumps(section_start)}\n"
    head += f"body_sha256: {sha(body.encode())}\n"
    return ("<!-- pagelog copy\n" + head + SEP + body).encode()


def make_receipt(copy: bytes, previous: bytes | None, *, alert: bool = True, rules="pagelog-rules-0.1-dev"):
    body = copy.decode().partition(SEP)[2]
    r = {
        "version": 3, "kind": "page", "id": "demo/20261127T050000Z", "watch": "demo",
        "stamp": "20261127T050000Z", "page": "https://example.test/pricing",
        "rules_version": rules, "verdict": "ALERT",
        "rule": "number rule: a number on a unit or date line changed (code rule)",
        "score": {"value": 2, "reason": "free grant cut"},
        "diff": {"removed": ["Free grants: 400000 GB-s per month"],
                 "added": ["Free grants: 300000 GB-s per month"]},
        "previous": {"box_path": "p", "box_file_id": "1",
                     "body_sha256": sha(previous.decode().partition(SEP)[2].encode())},
        "hashes": {"file_sha256": {"algo": "sha256", "of": "file", "value": sha(copy)},
                   "body_sha256": {"algo": "sha256", "of": "body", "value": sha(body.encode())}},
        "copy_filename": "20261127T050000Z.copy.md",
        "alert": ({"message_id": 7, "date": 1795000000, "prefix": sha(copy)[:16],
                   "prefix_of": "file_sha256"} if alert else None),
    }
    return json.loads(json.dumps(r))


@pytest.fixture(autouse=True)
def watch_rules(monkeypatch):
    """Until the watch module is merged, tiny stand-ins keep these tests runnable.
    Once it is built, the real functions run."""
    if I.resolve("pagelog.watch", "clean") is not None:
        return
    def clean(t, w):
        if w.section_start and w.section_start in t:
            t = t[t.index(w.section_start):]
        return "\n".join(x.strip() for x in t.splitlines() if x.strip())
    monkeypatch.setattr(I, "watch_clean", clean)
    monkeypatch.setattr(I, "watch_diff", lambda o, n: {
        "removed": [x for x in o.splitlines() if x not in n.splitlines()],
        "added": [x for x in n.splitlines() if x not in o.splitlines()]})

    def verdict(change, score, rules_version):
        v = {2: "ALERT"}.get((score or {}).get("score"), "UNKNOWN")
        return {"verdict": v, "rule": "number rule: a number on a unit or date line changed (code rule)"
                if v == "ALERT" else "none"}
    monkeypatch.setattr(I, "watch_verdict", verdict)


@pytest.fixture
def trio():
    prev, copy = make_copy(OLD), make_copy(NEW)
    return copy, prev, make_receipt(copy, prev)
