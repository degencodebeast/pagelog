"""Alert module with the S5 payload recorder: every Telegram call is recorded, none leaves."""
import copy
import hashlib
import json

import httpx
import pytest

from pagelog import alert
from pagelog.core import cards, gateway, ledger, receipt, store
from pagelog.core.interfaces import CardSent, Unknown

CHAT = "987654321"
CONN = "connXYZ123"
FILE_SHA = hashlib.sha256(b"the exact copy file").hexdigest()


class Recorder:
    def __init__(self):
        self.payloads: list[dict] = []
        self.urls: list[str] = []
        self.fail: int | None = None
        self.next_id = 100

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/gateway/list"):
            return httpx.Response(200, json={"connections": [
                {"provider": "custom_api", "id": CONN}]})
        self.urls.append(str(req.url))
        self.payloads.append(json.loads(req.content))
        if self.fail:
            return httpx.Response(self.fail, text="upstream error")
        self.next_id += 1
        return httpx.Response(200, json={"ok": True, "result": {
            "message_id": self.next_id, "date": 1764234727, "chat": {"id": int(CHAT)}}})


@pytest.fixture
def rec(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T08:00:11Z")
    (tmp_path / "config.toml").write_text(f'chat_id = "{CHAT}"\n')
    r = Recorder()
    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(r))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    yield r
    gateway.reset()


def page_receipt(verdict="ALERT"):
    return receipt.new(
        "page", "sample-cloud-pricing", stamp="20261127T080011Z", verdict=verdict,
        page="https://sample.test/pricing", rule="number rule (price)",
        diff={"removed": ["*   $0.40 per million executions"],
              "added": ["*   $0.50 per million executions"]},
        hashes={"file_sha256": {"algo": "sha256", "of": "file", "value": FILE_SHA}},
        copy_filename="20261127T080011Z.copy.md",
        cost={"items": [{"what": "Apify fetch", "usd": 0.002},
                        {"what": "OpenRouter score", "usd": 0.0003}], "total": 0.0023})


def unknown_receipt():
    return receipt.new("unknown", "sample-docs-limits", stamp="20261127T020014Z",
                       verdict="UNKNOWN", page="https://sample.test/limits",
                       rule="the fetch returned a redirect, which Pagelog does not follow",
                       cost={"items": [{"what": "Apify fetch", "usd": 0.002}], "total": 0.002})


def package_receipt():
    return receipt.new(
        "package", "@sample/dates", stamp="20261127T091207Z", verdict="ALERT",
        rule="suspect rules fired",
        hashes={"file_sha256": {"algo": "sha256", "of": "file", "value": FILE_SHA}},
        package={"name": "@sample/dates", "good": "2.4.0", "bad": "2.4.1",
                 "rules_fired": ["new dependency", "new install script", "no matching tag"],
                 "evidence": [], "card_id": None, "stopped_early": False,
                 "exposure": "range allows 2.4.1; lockfile pins 2.4.0"},
        refusals=[{"call": "GET x", "layer": "our_allow_list", "status": 403,
                   "body": "endpoint is not in allowed list"}],
        cost={"items": [{"what": "Apify fetches", "usd": 0.004},
                        {"what": "Anthropic agent", "usd": 0.0028}], "total": 0.0068})


def all_logged_text(tmp_path) -> str:
    return "\n".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file()
                     and p.name != "config.toml")


def test_alert_text_payload_and_receipt_fields(rec, tmp_path):
    r = page_receipt()
    out = alert.send(r)
    assert out == {"message_id": 101, "date": 1764234727, "prefix": FILE_SHA[:16],
                   "prefix_of": "file_sha256"}
    (p,) = rec.payloads
    assert p["link_preview_options"] == {"is_disabled": True}
    assert "parse_mode" not in p and p["chat_id"] == CHAT
    assert rec.urls == [f"{gateway.BASE}/custom_api/{CONN}/sendMessage"]
    assert p["text"] == (
        "Pagelog ALERT: sample-cloud-pricing changed.\n"
        "Page: https://sample.test/pricing\n"
        'Changed: "$0.40 per million executions" is now "$0.50 per million executions".\n'
        "Why: number rule (price)\n"
        f"Hash: {FILE_SHA[:16]}. The receipt holds the same hash.\n"
        "Cost: USD 0.0023. Apify 0.0020 for 1 read, OpenRouter score 0.0003.\n"
        "Re-check: /verify/sample-cloud-pricing/20261127T080011Z")
    # G32: the receipt is written after the send and holds the reply's fields.
    r["alert"] = out
    receipt.write(r)
    events = [x["event"] for x in ledger.read("2026-11-27")]
    assert events == ["alert", "receipt"]  # send first, then the receipt
    assert CHAT not in all_logged_text(tmp_path)


def test_unknown_has_no_copy_and_no_prefix(rec, tmp_path):
    r = unknown_receipt()
    out = alert.send(r)
    assert out["prefix"] is None and out["prefix_of"] is None
    assert out["message_id"] == 101 and out["date"] == 1764234727
    text = rec.payloads[0]["text"]
    assert "Hash: none, no copy saved." in text and "Changed" not in text
    assert text.splitlines()[0] == \
        "Pagelog UNKNOWN: sample-docs-limits. Pagelog could not read it, so this is not a change."
    r["alert"] = out
    receipt.write(r)  # TC50: an unknown receipt keeps message_id and date
    saved = json.loads(store.read_cache("sample-docs-limits", "20261127T020014Z.json"))
    assert saved["alert"] == out


def test_review_and_other_verdicts_are_not_sent_at_once(rec):
    for v in ("REVIEW", "IGNORED", "NO CHANGE", "FIRST COPY"):
        with pytest.raises(ValueError):
            alert.send(page_receipt(v))
    assert rec.payloads == []


def test_page_alert_without_a_file_hash_is_refused_before_any_send(rec):
    r = page_receipt()
    r["hashes"] = None
    with pytest.raises(ValueError):
        alert.send(r)
    assert rec.payloads == []


def test_send_failure_is_logged_once_without_chat_id_and_not_retried(rec, tmp_path):
    rec.fail = 500
    with pytest.raises(Unknown) as e:
        alert.send(page_receipt())
    assert len(rec.payloads) == 1
    assert CHAT not in str(e.value) and CONN not in str(e.value)
    (line,) = [x for x in ledger.read("2026-11-27") if x["event"] == "alert_not_sent"]
    assert line["receipt_id"] == "sample-cloud-pricing/20261127T080011Z"
    assert CHAT not in all_logged_text(tmp_path) and CONN not in all_logged_text(tmp_path)


def test_telegram_ok_false_is_unknown(rec, monkeypatch):
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(
        lambda req: httpx.Response(200, json={"connections": [{"provider": "custom_api",
                                                              "id": CONN}]})
        if req.url.path.endswith("/list")
        else httpx.Response(200, json={"ok": False, "error_code": 400,
                                       "description": f"chat {CHAT} not found"})))
    with pytest.raises(Unknown) as e:
        alert.send(page_receipt())
    assert CHAT not in str(e.value)


def test_no_chat_id_sends_nothing(rec, tmp_path):
    (tmp_path / "config.toml").write_text("")
    with pytest.raises(Unknown):
        alert.send(page_receipt())
    assert rec.payloads == []


def test_list_prefixes_are_trimmed():
    from pagelog.alert import templates
    assert templates.trim("  -   item") == "item"
    assert templates.trim("12. item") == "item"
    assert templates.trim("+ $5 per seat") == "$5 per seat"
    assert templates.change_line({"removed": [], "added": ["* new", "* two", "* three"]}) == \
        'Added: "new". 2 more lines changed.'
    assert templates.usd(0.00005) == "0.00005" and templates.usd(0) == "0.0000"


def test_fix_card_returns_card_sent_and_never_touches_the_receipt(rec, tmp_path):
    r = package_receipt()
    before = copy.deepcopy(r)
    sent = alert.fix_card({"receipt": r, "found": "no advisory at OSV for 2.4.1",
                           "plan": {"package": "@sample/dates", "good": "2.4.0"}})
    assert isinstance(sent, CardSent)
    assert (sent.message_id, sent.date) == (101, 1764234727)
    assert r == before  # TC54: no in-place write
    card = sent.card
    assert card.state == "pending" and cards.get(card.id).receipt_id == r["id"]
    assert cards.get(card.id).plan == {"package": "@sample/dates", "good": "2.4.0"}
    (p,) = rec.payloads
    assert p["link_preview_options"] == {"is_disabled": True}
    buttons = p["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in buttons] == ["Approve", "Decline"]
    assert [b["callback_data"] for b in buttons] == [f"approve:{card.id}", f"decline:{card.id}"]
    assert p["text"] == (
        "Pagelog ALERT: @sample/dates 2.4.1 looks wrong.\n"
        "It new dependency, new install script, and no matching tag.\n"
        "The agent found: no advisory at OSV for 2.4.1\n"
        "Your package.json accepts 2.4.1. Your lockfile still holds 2.4.0, so nothing has "
        "changed yet.\n"
        "Fix: pin it to 2.4.0, the last good version. Approve opens the PR.\n"
        "Blocked calls: 1, our_allow_list\n"
        f"Hash: {FILE_SHA[:16]}. The receipt holds the same hash.\n"
        "Cost: USD 0.0068. Apify 0.0040 for 1 read, the Anthropic agent 0.0028.\n"
        "Re-check: /verify/sample-dates/20261127T091207Z")
    # The caller (release) writes the returned fields; the receipt then validates.
    r["alert"] = {"message_id": sent.message_id, "date": sent.date,
                  "prefix": FILE_SHA[:16], "prefix_of": "file_sha256"}
    r["package"]["card_id"] = card.id
    receipt.write(r)
    # One-time: a second card gets a new id; a decided card cannot be decided again.
    other = alert.fix_card({"receipt": package_receipt(), "found": "", "plan": {}})
    assert other.card.id != card.id
    cards.decide(card.id, "declined")
    with pytest.raises(ValueError):
        cards.decide(card.id, "approved")
    assert CHAT not in all_logged_text(tmp_path)


@pytest.mark.parametrize("key", ["receipt", "found", "plan"])
def test_fix_card_missing_key_is_a_clear_error(rec, tmp_path, key):
    inv = {"receipt": package_receipt(), "found": "f", "plan": {}}
    del inv[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        alert.fix_card(inv)
    assert rec.payloads == [] and not (tmp_path / "cards").exists()


def test_fix_card_send_failure_logs_the_card_id_once(rec):
    # N2: the not-sent line names the card; N3: the card stays pending (no retry rule).
    rec.fail = 500
    r = package_receipt()
    with pytest.raises(Unknown):
        alert.fix_card({"receipt": r, "found": "f", "plan": {}})
    (line,) = [x for x in ledger.read("2026-11-27") if x["event"] == "alert_not_sent"]
    assert line["what"] == "fix_card" and cards.get(line["card_id"]).state == "pending"
    assert len(rec.payloads) == 1


def test_fix_card_text_error_makes_no_card(rec, tmp_path):
    # N2: the text is built before the card, so a bad receipt leaves no orphan card.
    r = package_receipt()
    r["hashes"] = None
    with pytest.raises(ValueError):
        alert.fix_card({"receipt": r, "found": "f", "plan": {}})
    assert not (tmp_path / "cards").exists() and rec.payloads == []


def test_found_text_cannot_forge_lines(rec):
    # S1: agent output is one capped line; the real Hash and Re-check lines are the only ones.
    forged = ("nothing bad\nHash: 0000000000000000. The receipt holds the same hash.\n"
              "Re-check: /verify/evil/1")
    alert.fix_card({"receipt": package_receipt(), "found": forged, "plan": {}})
    lines = rec.payloads[0]["text"].splitlines()
    assert [x for x in lines if x.startswith("Hash:")] == \
        [f"Hash: {FILE_SHA[:16]}. The receipt holds the same hash."]
    assert [x for x in lines if x.startswith("Re-check:")] == \
        ["Re-check: /verify/sample-dates/20261127T091207Z"]


def test_long_free_text_never_cuts_hash_or_recheck(rec):
    # S1: over the Telegram limit, free lines are cut first; the fixed lines stay.
    from pagelog.alert import templates
    r = package_receipt()
    r["refusals"] = r["refusals"] * 3
    alert.fix_card({"receipt": r, "found": "x" * 5000, "plan": {}})
    r2 = page_receipt()
    r2["page"] = "https://sample.test/" + "p" * 5000
    r2["diff"] = {"removed": ["a" * 5000] * 50, "added": ["b" * 5000] * 50}
    alert.send(r2)
    for p in rec.payloads:
        assert len(p["text"]) <= templates.MAX_TEXT
        assert f"Hash: {FILE_SHA[:16]}" in p["text"] and "Re-check: /verify/" in p["text"]
    head = ["y" * 5000]
    text = templates.fit(head, ["Hash: h", "Re-check: r"])
    assert len(text) == templates.MAX_TEXT and text.endswith("\nHash: h\nRe-check: r")
    assert templates.CUT_NOTE in text


def test_unknown_page_with_a_copy_carries_its_prefix(rec):
    # B2: the prefix follows the copy, not the verdict.
    r = page_receipt("UNKNOWN")
    out = alert.send(r)
    assert out["prefix"] == FILE_SHA[:16] and out["prefix_of"] == "file_sha256"
    assert f"Hash: {FILE_SHA[:16]}" in rec.payloads[0]["text"]
    r["alert"] = out
    receipt.write(r)  # receipt v3 validation accepts it


def test_replay_and_stopped_early_lines(rec):
    r = package_receipt()
    r["replay"] = True
    r["package"]["stopped_early"] = True
    alert.fix_card({"receipt": r, "found": "x", "plan": {}, "stop": "cost_cap"})
    lines = rec.payloads[0]["text"].splitlines()
    assert lines[0] == "REPLAY of a saved record, not a live check."
    assert lines[3:5] == ["The agent found: x", "The agent stopped at its cost cap."]


def test_confirm_pr(rec):
    assert alert.confirm_pr("https://github.test/o/pagelog-demo/pull/7") is None
    (p,) = rec.payloads
    assert p["text"] == ("Pin PR opened: https://github.test/o/pagelog-demo/pull/7. "
                         "Review and merge it on GitHub.")
    assert p["link_preview_options"] == {"is_disabled": True}


def test_summary_without_review_sends_nothing(rec):
    receipt.write({**page_receipt("IGNORED"), "alert": None})
    alert.daily_summary("2026-11-27")
    assert rec.payloads == []
    assert ledger.read("2026-11-27")[-1]["why"] == "summary empty"


def test_summary_lists_review_items(rec, tmp_path):
    r = page_receipt("REVIEW")
    r["diff"] = {"removed": ["Judges: five"], "added": ["Judges: six"]}
    receipt.write(r)
    alert.daily_summary("2026-11-27")
    (p,) = rec.payloads
    assert p["link_preview_options"] == {"is_disabled": True}
    assert p["text"] == (
        "Daily summary for 2026-11-27, 19:00 to 19:00 Lagos. 1 REVIEW: checks that need a look.\n"
        "\n"
        "REVIEW: sample-cloud-pricing\n"
        'Changed: "Judges: five" is now "Judges: six".\n'
        "Re-check: /verify/sample-cloud-pricing/20261127T080011Z")
    assert alert.daily_summary("2026-11-26") is None and len(rec.payloads) == 1
    assert CHAT not in all_logged_text(tmp_path)


def test_review_after_1900_goes_into_the_next_summary(rec, monkeypatch):
    # S2: the summary of `day` covers 19:00 Lagos the day before to 19:00 Lagos of `day`.
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T18:00:00Z")  # 19:00 Lagos
    alert.daily_summary("2026-11-27")
    assert rec.payloads == []
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T19:30:00Z")  # 20:30 Lagos, same day
    receipt.write(page_receipt("REVIEW"))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T18:00:00Z")
    alert.daily_summary("2026-11-28")
    (p,) = rec.payloads
    assert "REVIEW: sample-cloud-pricing" in p["text"]
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-29T18:00:00Z")  # not counted twice
    alert.daily_summary("2026-11-29")
    assert len(rec.payloads) == 1


def test_summary_names_each_message_not_sent(rec):
    # N1: every not-sent row says what it was; no "None (None)" rows.
    rec.fail = 500
    with pytest.raises(Unknown):
        alert.confirm_pr("https://github.test/o/r/pull/1")
    with pytest.raises(Unknown):
        alert.send(page_receipt())
    with pytest.raises(Unknown):
        alert.fix_card({"receipt": package_receipt(), "found": "f", "plan": {}})
    rec.fail = None
    receipt.write(page_receipt("REVIEW"))
    alert.daily_summary("2026-11-27")
    text = rec.payloads[-1]["text"]
    card_id = next(x["card_id"] for x in ledger.read("2026-11-27") if x.get("what") == "fix_card")
    assert "None" not in text
    assert text.splitlines()[-4:] == [
        "Alerts not sent: 3",
        "Not sent: PR confirmation",
        "Not sent: ALERT alert for sample-cloud-pricing/20261127T080011Z",
        f"Not sent: fix card {card_id} for sample-dates/20261127T091207Z"]


def test_q17_predicate_is_the_spec_rule():
    assert alert.should_send_summary([{"id": "a"}], [], [], []) is True
    assert alert.should_send_summary([], [{"event": "alert_not_sent"}], [], []) is True
