import json

import pytest

from pagelog.verify import from_url_with, main, recheck
from tests.verify.conftest import NEW, make_copy, make_receipt


def test_pass_on_untouched_files(trio):
    copy, prev, r = trio
    out = recheck(copy, prev, r)
    print(out)
    assert out["result"] == "PASS"
    assert out["recorded_alert"]["date"] == 1795000000
    assert "witness" not in out


def test_mismatch_after_one_edited_byte(trio):
    copy, prev, r = trio
    out = recheck(copy[:-3] + b"X" + copy[-2:], prev, r)
    print(out)
    assert out["result"] == "MISMATCH" and "copy hash" in out["reason"]


def test_mismatch_on_previous_copy(trio):
    copy, prev, r = trio
    out = recheck(copy, prev.replace(b"400000", b"400001"), r)
    assert out["result"] == "MISMATCH" and "previous" in out["reason"]


def test_mismatch_on_alert_prefix(trio):
    copy, prev, r = trio
    r["alert"]["prefix"] = "0" * 16
    out = recheck(copy, prev, r)
    assert out["result"] == "MISMATCH" and "prefix" in out["reason"]


def test_rules_changed_is_labelled_with_today(trio):
    copy, prev, r = trio
    r["rules_version"] = "pagelog-rules-old"
    r["verdict"] = "REVIEW"
    r["rule"] = "score 1"
    r["score"]["value"] = 1
    out = recheck(copy, prev, r, rules_version="pagelog-rules-new")
    print(out)
    assert out["result"] == "RULES CHANGED"
    assert out["today_labelled"] and out["today_rules_version"] == "pagelog-rules-new"


def test_wrong_verdict_under_same_rules_is_mismatch(trio):
    copy, prev, r = trio
    r["verdict"] = "IGNORED"
    assert recheck(copy, prev, r)["result"] == "MISMATCH"


def test_never_calls_the_model(trio, monkeypatch):
    from pagelog.core import interfaces as I
    monkeypatch.setattr(I, "watch_score", lambda c: pytest.fail("model call"), raising=False)
    assert recheck(*trio)["result"] == "PASS"


def test_needs_previous_copy(trio):
    copy, _, r = trio
    with pytest.raises(ValueError, match="needs the previous copy"):
        recheck(copy, None, r)


def test_first_copy_needs_no_previous():
    copy = make_copy(NEW)
    r = make_receipt(copy, make_copy("x\n"))
    r.update(verdict="FIRST COPY", rule="no previous copy: nothing to compare, no score",
             previous=None, diff=None, score=None, alert=None)
    assert recheck(copy, None, r)["result"] == "PASS"


def test_record_only_for_unknown_keeps_message_id_and_date():
    r = {"version": 3, "kind": "unknown", "id": "demo/20261127T050000Z", "watch": "demo",
         "verdict": "UNKNOWN", "rule": "fetch failed",
         "alert": {"message_id": 9, "date": 1795000100, "prefix": None, "prefix_of": None}}
    out = recheck(None, None, r)
    print(out)
    assert out["result"] == "RECORD ONLY"
    assert out["recorded_alert"] == {"message_id": 9, "date": 1795000100, "prefix": None}
    assert out["recorded_verdict"] == "UNKNOWN"


def test_record_only_checks_fields():
    r = {"version": 3, "kind": "breach", "id": "x/1", "watch": "x", "verdict": None,
         "copy_filename": "a.copy.md"}
    assert recheck(None, None, r)["result"] == "MISMATCH"


def test_package_says_suspect_rules_not_built(trio):
    copy, _, r = trio
    r.update(kind="package", previous=None, diff=None, score=None, tags=["v1.0.0"])
    r["hashes"] = {"file_sha256": {"value": __import__("hashlib").sha256(copy).hexdigest()}}
    r["alert"] = None
    from pagelog.core import interfaces as I
    if I.resolve("pagelog.release", "suspect") is not None:
        pytest.skip("suspect rules are built")
    out = recheck(copy, None, r)
    assert out["result"] == "RECORD ONLY" and "suspect rules not built yet" in out["reason"]


def test_from_url_uses_injected_fetch(trio):
    copy, prev, r = trio
    files = {"/receipt.json": json.dumps(r).encode(), "/copy": copy, "/previous": prev}
    out = from_url_with("https://x.test/verify/demo/20261127T050000Z/", lambda u: files[u.rsplit("Z", 1)[1]])
    assert out["result"] == "PASS"


def test_cli_files_and_stop(trio, tmp_path, capsys):
    copy, prev, r = trio
    paths = []
    for name, data in (("copy", copy), ("prev", prev), ("r", json.dumps(r).encode())):
        (tmp_path / name).write_bytes(data)
        paths.append(str(tmp_path / name))
    assert main(["--files", *paths]) == 0
    assert "\nPASS:" in capsys.readouterr().out
    (tmp_path / "copy").write_bytes(copy.replace(b"300000", b"300001"))
    assert main(["--files", *paths]) == 1
    assert "\nMISMATCH:" in capsys.readouterr().out
    assert main(["--files", paths[0], paths[2]]) == 2
    assert "needs the previous copy" in capsys.readouterr().err


def test_section_start_from_the_copy_header_is_used_in_the_replay():
    top_old, top_new = "Banner: sale ends Friday\n", "Banner: sale ends Monday\n"
    prev = make_copy(top_old + "## Plans\nPrice: 5 USD per month\n", section_start="## Plans")
    copy = make_copy(top_new + "## Plans\nPrice: 7 USD per month\n", section_start="## Plans")
    r = make_receipt(copy, prev)
    r["diff"] = {"removed": ["Price: 5 USD per month"], "added": ["Price: 7 USD per month"]}
    assert recheck(copy, prev, r)["result"] == "PASS"
    # the same text with no section lines cleans differently, so the saved diff no longer matches
    plain = make_copy(top_new + "## Plans\nPrice: 7 USD per month\n")
    prev_plain = make_copy(top_old + "## Plans\nPrice: 5 USD per month\n")
    r2 = make_receipt(plain, prev_plain)
    r2["diff"] = r["diff"]
    assert recheck(plain, prev_plain, r2)["result"] == "MISMATCH"
