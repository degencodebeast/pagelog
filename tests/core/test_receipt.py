import json
from pathlib import Path

import pytest

from pagelog.core import receipt, store

FIX = Path(__file__).parent.parent / "fixtures" / "05a"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T12:00:00Z")
    monkeypatch.setattr(store, "BOX", store.MemoryBox())


def test_new_has_every_v3_key_and_id():
    r = receipt.new("page", "demo-pricing")
    assert r["version"] == 3 and r["id"] == "demo-pricing/20261127T120000Z"
    for k in ("kind", "tags", "replay", "copy_filename", "package", "injection_flags",
              "rules_version", "cost", "refusals", "tool_calls", "key_scan", "render", "region_note"):
        assert k in r
    assert r["replay"] is False and r["injection_flags"] == []


def test_new_rejects_unknown_field():
    with pytest.raises(TypeError):
        receipt.new("page", "w", bogus=1)


@pytest.mark.parametrize("kind", ["unknown", "breach", "approve"])
def test_no_copy_kinds_need_null_copy_fields(kind):
    receipt.validate(receipt.new(kind, "w"))
    for field, value in (("copy_filename", "x.copy.md"), ("diff", {"removed": [], "added": []}),
                         ("score", {"value": 1}), ("hashes", {})):
        with pytest.raises(ValueError, match="no copy"):
            receipt.validate(receipt.new(kind, "w", **{field: value}))


def test_unknown_alert_keeps_message_id_and_date_with_null_prefix():
    alert = {"message_id": 5, "date": 1795000000, "prefix": None, "prefix_of": None}
    r = receipt.new("unknown", "w", alert=alert)
    receipt.validate(r)
    assert receipt.load(receipt.to_bytes(r))["alert"] == alert
    for bad in ({"prefix": "a" * 16, "prefix_of": "file_sha256"}, {"prefix_of": "file_sha256"}):
        with pytest.raises(ValueError):
            receipt.validate(receipt.new("unknown", "w", alert={**alert, **bad}))


@pytest.mark.parametrize("kind", ["breach", "approve"])
def test_breach_and_approve_keep_alert_null(kind):
    assert receipt.new(kind, "w")["alert"] is None
    with pytest.raises(ValueError, match="alert"):
        receipt.validate(receipt.new(kind, "w", alert={"message_id": 1, "date": 1,
                                                       "prefix": None, "prefix_of": None}))


def test_alert_prefix_must_name_file_hash():
    r = receipt.new("page", "w", alert={"message_id": 1, "date": 1, "prefix": "a" * 16})
    with pytest.raises(ValueError, match="prefix_of"):
        receipt.validate(r)


def test_bad_kind_and_verdict():
    with pytest.raises(ValueError):
        receipt.validate(receipt.new("nope", "w"))
    with pytest.raises(ValueError):
        receipt.validate(receipt.new("page", "w", verdict="MAYBE"))


def test_load_v2_gives_v3_shape_without_rewriting():
    v2 = {"version": 2, "kind": "pagelog-receipt", "slug": "demo-pricing",
          "page": "https://example.test/p", "box_path": "pagelog-evidence/demo-pricing/20261127T003653Z.md",
          "box_file_id": "1", "body_sha256": "ab" * 32, "file_bytes": 10,
          "hashes": {"file_sha256": {"value": "cd" * 32}}}
    before = json.dumps(v2, sort_keys=True)
    r = receipt.load(json.dumps(v2))
    assert json.dumps(v2, sort_keys=True) == before
    assert r["version"] == 2 and r["kind"] == "page" and r["watch"] == "demo-pricing"
    assert r["id"] == "demo-pricing/20261127T003653Z" and r["copy_filename"] == "20261127T003653Z.md"
    assert r["tags"] is None and r["replay"] is False and r["package"] is None


def test_load_v1_builds_hashes_from_body_hash():
    v1 = {"kind": "pagelog-receipt", "slug": "w", "box_path": "pagelog-evidence/w/20260101T000000Z.md",
          "body_sha256": "ab" * 32}
    r = receipt.load(v1)
    assert r["version"] == 1 and r["hashes"]["body_sha256"]["value"] == "ab" * 32


def test_load_v3_roundtrip_and_future_version():
    r = receipt.new("page", "w", verdict="ALERT")
    assert receipt.load(receipt.to_bytes(r)) == r
    with pytest.raises(ValueError, match="newer"):
        receipt.load({"version": 4})


def test_write_puts_same_bytes_in_box_cache_and_ledger():
    from pagelog.core import ledger
    r = receipt.new("unknown", "w", verdict="UNKNOWN", cost={"items": [], "total": 0.00005})
    saved = receipt.write(r)
    box = store.BOX.files["pagelog-evidence/w/20261127T120000Z.json"]
    assert box == Path(saved.cache_path).read_bytes() == receipt.to_bytes(r)
    line = ledger.read("2026-11-27")[-1]
    assert line["event"] == "receipt" and line["receipt_sha256"] == saved.receipt_sha256


def test_write_refuses_invalid_receipt():
    with pytest.raises(ValueError):
        receipt.write(receipt.new("breach", "w", copy_filename="x"))
    assert store.BOX.files == {}


def test_hash_block_names_the_bytes():
    saved = store.save_copy("w", "20261127T120000Z", "page", b"hello")
    h = receipt.hash_block(saved, "ab" * 32)
    assert h["file_sha256"]["of"] == "file" and h["body_sha256"]["of"] == "body"
    assert h["box_sha1"]["value"] == saved.box_sha1


def _page_alert(prefix, prefix_of="file_sha256"):
    h = {"file_sha256": {"value": "ab" * 32}}
    return receipt.new("page", "w", hashes=h, alert={"message_id": 1, "date": 1,
                                                     "prefix": prefix, "prefix_of": prefix_of})


@pytest.mark.parametrize("kind", ["page", "package"])
def test_sent_alert_needs_the_16_hex_file_prefix(kind):
    h = {"file_sha256": {"value": "ab" * 32}}
    a = {"message_id": 1, "date": 1, "prefix": "ab" * 8, "prefix_of": "file_sha256"}
    receipt.validate(receipt.new(kind, "w", hashes=h, alert=a))
    for bad in (None, "", "zz" * 8, "AB" * 8, "ab" * 7, "cd" * 8):
        with pytest.raises(ValueError):
            receipt.validate(receipt.new(kind, "w", hashes=h, alert={**a, "prefix": bad}))
    with pytest.raises(ValueError):
        receipt.validate(receipt.new(kind, "w", alert=a))  # no hashes to match
    with pytest.raises(ValueError):
        receipt.validate(_page_alert("ab" * 8, prefix_of=None))


def test_v1_flat_hashes_are_kept():
    v1 = {"kind": "pagelog-receipt", "slug": "w", "box_path": "pagelog-evidence/w/20260101T000000Z.md",
          "body_sha256": "ab" * 32, "file_sha256": "cd" * 32, "box_sha1": "ef" * 20}
    h = receipt.load(v1)["hashes"]
    assert h["file_sha256"]["value"] == "cd" * 32 and h["box_sha1"]["value"] == "ef" * 20
    assert h["body_sha256"]["value"] == "ab" * 32 and h["file_sha256"]["of"] == "file"
