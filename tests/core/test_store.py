import hashlib
import json

import httpx
import pytest

from pagelog.core import gateway, receipt, store
from pagelog.core.interfaces import NotVerified


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    return tmp_path


def test_slug():
    assert store.slug("@u/p") == "u-p"
    assert store.slug("Demo Pricing") == "demo-pricing"
    with pytest.raises(ValueError):
        store.slug("///")


@pytest.mark.parametrize("kind,suffix", [("page", ".copy.md"), ("npm", ".copy.json"),
                                         ("release_page", ".release-page.md")])
def test_save_copy_names_by_content_type(env, kind, suffix):
    s = store.save_copy("w", "20261127T120000Z", kind, b"data")
    assert s.name == "20261127T120000Z" + suffix
    assert s.box_path == f"pagelog-evidence/w/{s.name}"
    assert store.BOX.files[s.box_path] == (env / "cache" / "w" / s.name).read_bytes() == b"data"
    assert s.file_sha256 == hashlib.sha256(b"data").hexdigest()
    assert s.box_sha1 == hashlib.sha1(b"data").hexdigest()


def test_sha1_mismatch_is_not_verified_and_cache_stays_empty(env):
    store.BOX = store.MemoryBox(corrupt=True)
    with pytest.raises(NotVerified):
        store.save_copy("w", "20261127T120000Z", "page", b"data")
    assert not (env / "cache").exists()


def test_scoped_package_slug_never_puts_slash_in_box(env):
    s = store.save_copy(store.slug("@u/p"), "20261127T120000Z", "npm", b"{}")
    assert s.box_path == "pagelog-evidence/u-p/20261127T120000Z.copy.json"


def test_latest_copy_reads_cache_only(env):
    assert store.latest_copy("w", "page") is None
    store.save_copy("w", "20261127T100000Z", "page", b"old")
    store.save_copy("w", "20261127T110000Z", "page", b"new")
    store.save_copy("w", "20261127T120000Z", "npm", b"{}")
    assert store.latest_copy("w", "page") == ("20261127T110000Z.copy.md", b"new")
    assert store.read_cache("w", "20261127T100000Z.copy.md") == b"old"


def test_list_receipts_newest_first_and_limited(env):
    for i, w in enumerate(["a", "b", "a"]):
        r = receipt.new("unknown", w, stamp=f"20261127T1{i}0000Z", verdict="UNKNOWN")
        receipt.write(r)
    store.save_copy("a", "20261127T190000Z", "npm", b"{}")  # copy json is not a receipt
    got = store.list_receipts(2)
    assert [r["id"] for r in got] == ["a/20261127T120000Z", "b/20261127T110000Z"]
    assert len(store.list_receipts(10)) == 3


def test_gateway_box_uploads_with_sha1_through_the_connector(monkeypatch, env):
    """GatewayBox against a fake Box behind the connector list."""
    uploaded, folders = {}, {}

    def h(req: httpx.Request):
        path = req.url.path
        if path.endswith("/v1/gateway/list"):
            return httpx.Response(200, json={"connections": [{"provider": "box", "id": "c1"}]})
        if "/2.0/folders" in path and req.method == "GET":
            parent = path.split("/")[-2]
            return httpx.Response(200, json={"entries": [
                {"type": "folder", "name": n, "id": i} for (p, n), i in folders.items() if p == parent]})
        if path.endswith("/2.0/folders") and req.method == "POST":
            b = json.loads(req.content)
            folders[(b["parent"]["id"], b["name"])] = str(100 + len(folders))
            return httpx.Response(201, json={"id": folders[(b["parent"]["id"], b["name"])]})
        if path.endswith("/upload/files/content"):
            raw = req.content
            data = raw.split(b"\r\n\r\n", 2)[2].rsplit(b"\r\n--", 1)[0]
            uploaded["data"] = data
            return httpx.Response(201, json={"entries": [{"id": "f1", "sha1": hashlib.sha1(data).hexdigest()}]})
        return httpx.Response(404, text="?")

    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(h))
    monkeypatch.setattr(store, "BOX", None)
    s = store.save_copy("w", "20261127T120000Z", "page", b"hello")
    assert uploaded["data"] == b"hello" and s.box_file_id == "f1"
    gateway.reset()


def test_path_names_and_stamps_are_refused(env):
    store.save_copy("w", "20261127T120000Z", "page", b"x")
    for bad in ("../../cards/abc.json", "../x.copy.md", "a/b.json", "x.json"):
        with pytest.raises(ValueError):
            store.read_cache("w", bad)
    for bad in ("../20261127T120000Z", "2026", "20261127T120000Z/../x"):
        with pytest.raises(ValueError):
            store.save_copy("w", bad, "page", b"x")
        with pytest.raises(ValueError):
            store.save_receipt("w", bad, b"{}")


@pytest.mark.parametrize("limit", [0, -1])
def test_list_receipts_nonpositive_limit_is_empty(env, limit):
    receipt.write(receipt.new("unknown", "w", verdict="UNKNOWN"))
    assert store.list_receipts(limit) == []


def test_receipt_id_uses_the_watch_slug(env):
    r = receipt.new("unknown", "@u/p", verdict="UNKNOWN", stamp="20261127T120000Z")
    saved = receipt.write(r)
    assert r["id"] == saved.id == "u-p/20261127T120000Z" and r["watch"] == "u-p"
    assert store.list_receipts(5)[0]["id"] == r["id"]


def test_memorybox_duplicate_is_unknown_like_a_409(env):
    from pagelog.core.interfaces import Unknown
    store.save_copy("w", "20261127T120000Z", "page", b"x")
    with pytest.raises(Unknown):
        store.save_copy("w", "20261127T120000Z", "page", b"x")


@pytest.mark.parametrize("reply", [{"entries": []}, {"nope": 1}, {"entries": [{}]}])
def test_odd_box_upload_reply_is_unknown(monkeypatch, env, reply):
    from pagelog.core.interfaces import Unknown

    def h(req):
        p = req.url.path
        if p.endswith("/v1/gateway/list"):
            return httpx.Response(200, json={"connections": [{"provider": "box", "id": "c1"}]})
        if req.method == "GET":
            return httpx.Response(200, json={"entries": [{"type": "folder", "name": "pagelog-evidence", "id": "1"},
                                                         {"type": "folder", "name": "w", "id": "2"}]})
        return httpx.Response(201, json=reply)

    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(h))
    monkeypatch.setattr(store, "BOX", None)
    with pytest.raises(Unknown):
        store.save_copy("w", "20261127T120000Z", "page", b"x")
    gateway.reset()


def test_odd_folder_reply_is_unknown(monkeypatch, env):
    from pagelog.core.interfaces import Unknown

    def h(req):
        if req.url.path.endswith("/v1/gateway/list"):
            return httpx.Response(200, json={"connections": [{"provider": "box", "id": "c1"}]})
        return httpx.Response(200, json={"entries": [{"type": "folder"}]})  # no name match, create has no id

    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(h))
    monkeypatch.setattr(store, "BOX", None)
    with pytest.raises(Unknown):
        store.save_copy("w", "20261127T120000Z", "page", b"x")
    gateway.reset()


@pytest.mark.parametrize("stamp", ["../../../escaped", "x/../../y", "20261127T120000Z/x"])
def test_bad_stamp_never_reaches_box(env, stamp):
    with pytest.raises(ValueError):
        store.save_copy("w", stamp, "page", b"x")
    with pytest.raises(ValueError):
        store.save_receipt("w", stamp, b"{}")
    with pytest.raises(ValueError):
        receipt.write(receipt.new("unknown", "w", stamp=stamp, verdict="UNKNOWN"))
    assert store.BOX.files == {} and not (env / "cache").exists()
    from pagelog.core import ledger
    assert all(e["event"] != "receipt" for e in ledger.read("2026-11-27"))
