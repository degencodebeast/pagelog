"""08e (Q17): the summary is sent for a REVIEW, an alert not sent, a missed slot or a check
skipped at the cap; a quiet day sends nothing. Zero count lines are left out."""
import pytest

from pagelog import alert
from pagelog.core import ledger, receipt
from pagelog.core.interfaces import Unknown

from test_alert import page_receipt, rec  # noqa: F401

DAY = "2026-11-27"


def _missed():
    ledger.append({"event": "slot", "job": "check", "status": "missed", "why": "service stopping"})


def _skipped():
    ledger.append({"event": "check_skipped", "watch": "a", "what": "day cap reached"})


def _not_sent(rec):  # noqa: F811
    rec.fail = 500
    with pytest.raises(Unknown):
        alert.send(page_receipt())
    rec.fail = None
    rec.payloads.clear()


def test_alert_not_sent_alone_sends_summary(rec):  # noqa: F811
    _not_sent(rec)
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    assert "alerts not sent: 1" in p["text"].splitlines()
    assert "missed checks" not in p["text"] and "budget cap" not in p["text"]


def test_missed_slot_alone_sends_summary(rec):  # noqa: F811
    _missed()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    assert p["text"].splitlines()[-1] == "missed checks: 1"
    assert p["text"].startswith(f"Daily summary {DAY} (19:00 to 19:00 Lagos): 0 REVIEW")


def test_skipped_at_cap_alone_sends_summary(rec):  # noqa: F811
    _skipped()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    assert p["text"].splitlines()[-1] == "checks skipped at the budget cap: 1"


def test_other_slot_or_status_is_not_a_missed_check(rec):  # noqa: F811
    ledger.append({"event": "slot", "job": "check", "status": "ok"})
    ledger.append({"event": "digest", "job": "summary", "status": "missed"})
    alert.daily_summary(DAY)
    assert rec.payloads == []


def test_quiet_day_sends_nothing(rec):  # noqa: F811
    alert.daily_summary(DAY)
    assert rec.payloads == []
    last = ledger.read(DAY)[-1]
    assert (last["event"], last["sent"], last["why"]) == ("summary", False, "summary empty")


def _failed_summary_day(rec, monkeypatch):  # noqa: F811
    """A summary send for DAY fails at 19:00 Lagos; the line falls in the window of the next day."""
    rec.fail = 500
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T18:00:00Z")
    with pytest.raises(Unknown):
        alert.daily_summary(DAY)
    assert ledger.read(DAY)[-1]["event"] == "alert_not_sent"
    rec.fail = None
    rec.payloads.clear()
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T18:00:00Z")


def test_failed_summary_send_alone_sends_nothing(rec, monkeypatch):  # noqa: F811
    _missed()
    _failed_summary_day(rec, monkeypatch)
    alert.daily_summary("2026-11-28")
    assert rec.payloads == []


def test_earlier_summary_line_after_counts_and_not_counted(rec, monkeypatch):  # noqa: F811
    _missed()
    _failed_summary_day(rec, monkeypatch)
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:00Z")
    _missed()
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T18:00:00Z")
    alert.daily_summary("2026-11-28")
    (p,) = rec.payloads
    print(p["text"])
    assert p["text"].splitlines()[-3:] == ["missed checks: 1", "",
                                           f"earlier summary not sent: {DAY}"]
    assert "alerts not sent" not in p["text"]


def test_all_four_triggers(rec):  # noqa: F811
    receipt.write(page_receipt("REVIEW"))
    _not_sent(rec)
    _missed()
    _missed()
    _skipped()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    print(p["text"])
    lines = p["text"].splitlines()
    assert lines[0].endswith(": 1 REVIEW")
    assert "REVIEW: sample-cloud-pricing" in lines
    i = lines.index("alerts not sent: 1")
    assert lines.index("REVIEW: sample-cloud-pricing") < i
    assert lines[i:] == ["alerts not sent: 1",
                         "Not sent: ALERT alert for sample-cloud-pricing/20261127T080011Z",
                         "", "missed checks: 2", "", "checks skipped at the budget cap: 1"]


def test_zero_count_lines_are_left_out(rec):  # noqa: F811
    receipt.write(page_receipt("REVIEW"))
    alert.daily_summary(DAY)
    text = rec.payloads[0]["text"]
    for word in ("alerts not sent", "missed checks", "budget cap", "checks failed"):
        assert word not in text


def test_predicate():
    f = alert.should_send_summary
    x = [{"event": "e"}]
    assert f([], [], [], []) is False
    assert f(x, [], [], []) is True
    assert f([], x, [], []) is True
    assert f([], [], x, []) is True
    assert f([], [], [], x) is True
