"""Alert module with the S5 payload recorder: every Telegram call is recorded, none leaves."""
import hashlib
import json

import httpx
import pytest

from pagelog import alert
from pagelog.core import cards, gateway, ledger, receipt, store
from pagelog.core.interfaces import Unknown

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
                 "exposure": "range exposed, lockfile safe"},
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
        "ALERT: sample-cloud-pricing\n"
        "Page: https://sample.test/pricing\n"
        "Changed: $0.40 per million executions to $0.50 per million executions\n"
        "Rule: number rule (price)\n"
        f"Hash: {FILE_SHA[:16]} (first 16 hex of the copy's SHA-256)\n"
        "Cost: USD 0.0023 (Apify fetch 0.0020, OpenRouter score 0.0003)\n"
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
    assert "Hash: no copy" in text and "Changed" not in text
    assert text.splitlines()[0] == "UNKNOWN: sample-docs-limits"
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
        "Added: new (+2 more lines)"
    assert templates.usd(0.00005) == "0.00005" and templates.usd(0) == "0.0000"


def test_fix_card_is_pending_one_time_and_fills_the_receipt(rec, tmp_path):
    r = package_receipt()
    card = alert.fix_card({"receipt": r, "found": "no advisory at OSV for 2.4.1",
                           "plan": {"package": "@sample/dates", "good": "2.4.0"}})
    assert card.state == "pending" and cards.get(card.id).receipt_id == r["id"]
    (p,) = rec.payloads
    assert p["link_preview_options"] == {"is_disabled": True}
    buttons = p["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in buttons] == ["Approve", "Decline"]
    assert [b["callback_data"] for b in buttons] == [f"approve:{card.id}", f"decline:{card.id}"]
    assert p["text"] == (
        "Suspect release: @sample/dates 2.4.1\n"
        "Rules fired: new dependency, new install script, no matching tag\n"
        "Agent found: no advisory at OSV for 2.4.1\n"
        "Your repo: range exposed, lockfile safe\n"
        "Fix: pin @sample/dates to 2.4.0 (last good version)\n"
        "Refused calls: 1 (our_allow_list)\n"
        f"Hash: {FILE_SHA[:16]} (first 16 hex of the copy's SHA-256)\n"
        "Cost: USD 0.0068 (Apify fetches 0.0040, Anthropic agent 0.0028)\n"
        "Re-check: /verify/sample-dates/20261127T091207Z")
    assert r["alert"]["prefix"] == FILE_SHA[:16] and r["alert"]["message_id"] == 101
    assert r["package"]["card_id"] == card.id
    receipt.write(r)
    # One-time: a second card gets a new id; a decided card cannot be decided again.
    other = alert.fix_card({"receipt": package_receipt(), "found": "", "plan": {}})
    assert other.id != card.id
    cards.decide(card.id, "declined")
    with pytest.raises(ValueError):
        cards.decide(card.id, "approved")
    assert CHAT not in all_logged_text(tmp_path)


def test_replay_and_stopped_early_lines(rec):
    r = package_receipt()
    r["replay"] = True
    r["package"]["stopped_early"] = True
    alert.fix_card({"receipt": r, "found": "x", "plan": {}})
    lines = rec.payloads[0]["text"].splitlines()
    assert lines[0] == "Replay of a saved record"
    assert lines[4] == "Agent stopped early at its cost cap; findings so far are above"


def test_confirm_pr(rec):
    assert alert.confirm_pr("https://github.test/o/pagelog-demo/pull/7") is None
    (p,) = rec.payloads
    assert p["text"] == "Pin PR opened: https://github.test/o/pagelog-demo/pull/7"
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
        "Daily summary 2026-11-27: 1 REVIEW\n"
        "\n"
        "REVIEW: sample-cloud-pricing\n"
        "Changed: Judges: five to Judges: six\n"
        "Re-check: /verify/sample-cloud-pricing/20261127T080011Z")
    assert alert.daily_summary("2026-11-26") is None and len(rec.payloads) == 1
    assert CHAT not in all_logged_text(tmp_path)


def test_q17_predicate_is_the_spec_rule():
    assert alert.should_send_summary([{"id": "a"}], []) is True
    assert alert.should_send_summary([], [{"event": "alert_not_sent"}]) is False


def test_fix_card_sets_exactly_the_receipt_fields_the_caller_writes(rec):
    r = package_receipt()
    before = {k: v for k, v in r.items() if k not in ("alert", "package")}
    card = alert.fix_card({"receipt": r, "found": "f", "plan": {"good": "2.4.0"}})
    assert r["alert"] == {"message_id": 101, "date": 1764234727, "prefix": FILE_SHA[:16],
                          "prefix_of": "file_sha256"}
    assert r["package"] == {**package_receipt()["package"], "card_id": card.id}
    assert {k: v for k, v in r.items() if k not in ("alert", "package")} == before
    assert cards.get(card.id).plan == {"good": "2.4.0"}


@pytest.mark.parametrize("key", ["receipt", "found", "plan"])
def test_fix_card_missing_key_is_a_clear_error(rec, tmp_path, key):
    inv = {"receipt": package_receipt(), "found": "f", "plan": {}}
    del inv[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        alert.fix_card(inv)
    assert rec.payloads == [] and not (tmp_path / "cards").exists()


def test_fix_card_send_failure_leaves_the_receipt_unchanged(rec):
    rec.fail = 500
    r = package_receipt()
    with pytest.raises(Unknown):
        alert.fix_card({"receipt": r, "found": "f", "plan": {}})
    assert r["alert"] is None and r["package"]["card_id"] is None
