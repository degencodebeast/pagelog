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
    assert "Alerts not sent: 1" in p["text"].splitlines()
    assert "Missed checks" not in p["text"] and "budget cap" not in p["text"]


def test_missed_slot_alone_sends_summary(rec):  # noqa: F811
    _missed()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    assert p["text"].splitlines()[-1] == "Missed checks: 1"
    assert p["text"].startswith(f"Daily summary for {DAY}, 19:00 to 19:00 Lagos. 0 REVIEW: checks that need a look.")


def test_skipped_at_cap_alone_sends_summary(rec):  # noqa: F811
    _skipped()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    assert p["text"].splitlines()[-1] == "Checks skipped at the budget cap: 1"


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
    assert p["text"].splitlines()[-3:] == ["Missed checks: 1", "",
                                           f"Earlier summary not sent: {DAY}"]
    assert "Alerts not sent" not in p["text"]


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
    assert lines[0].endswith(". 1 REVIEW: checks that need a look.")
    assert "REVIEW: sample-cloud-pricing" in lines
    i = lines.index("Alerts not sent: 1")
    assert lines.index("REVIEW: sample-cloud-pricing") < i
    assert lines[i:] == ["Alerts not sent: 1",
                         "Not sent: ALERT alert for sample-cloud-pricing/20261127T080011Z",
                         "", "Missed checks: 2", "", "Checks skipped at the budget cap: 1"]


def test_zero_count_lines_are_left_out(rec):  # noqa: F811
    receipt.write(page_receipt("REVIEW"))
    alert.daily_summary(DAY)
    text = rec.payloads[0]["text"]
    for word in ("Alerts not sent", "Missed checks", "budget cap", "Checks failed"):
        assert word not in text


def test_predicate():
    f = alert.should_send_summary
    x = [{"event": "e"}]
    assert f([], [], [], []) is False
    assert f(x, [], [], []) is True
    assert f([], x, [], []) is True
    assert f([], [], x, []) is True
    assert f([], [], [], x) is True


def test_missed_summary_slot_is_an_earlier_summary_not_a_missed_check(rec, monkeypatch):  # noqa: F811
    from pagelog.service import jobs
    monkeypatch.setattr(jobs, "_STOPPING", jobs.threading.Event())
    jobs._STOPPING.set()
    jobs.run("slot", "summary", "pagelog-summary", ["summary"])  # a real missed line
    alert.daily_summary(DAY)
    assert rec.payloads == []  # alone it sends nothing
    jobs.run("slot", "check", "pagelog-check", ["check", "--all"])  # a missed check counts
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    print(p["text"])
    assert p["text"].splitlines()[-3:] == ["Missed checks: 1", "",
                                           f"Earlier summary not sent: {DAY}"]


def test_counts_survive_the_length_cut(rec):  # noqa: F811
    diff = {"removed": ["a" * 300], "added": ["b" * 300]}
    for i in range(14):
        receipt.write(receipt.new(
            "page", f"watch-{i:02d}", stamp=f"20261127T0800{i:02d}Z", verdict="REVIEW",
            page="https://sample.test/p", rule="number rule (price)", diff=diff,
            hashes={"file_sha256": {"algo": "sha256", "of": "file", "value": "0" * 64}},
            copy_filename="c.md", cost={"items": [], "total": 0.0}))
    _missed()
    _skipped()
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    text = p["text"]
    print(text[-160:], len(text))
    assert len(text) <= 4096
    assert text.splitlines()[-3:] == ["Missed checks: 1", "",
                                      "Checks skipped at the budget cap: 1"]
    assert text.count("REVIEW: watch-") < 14


def test_not_sent_rows_are_capped_at_twenty(rec):  # noqa: F811
    for i in range(25):
        ledger.append({"event": "alert_not_sent", "what": "alert", "receipt_id": f"w/{i}",
                       "verdict": "ALERT", "why": "x"})
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    lines = p["text"].splitlines()
    print(p["text"])
    assert "Alerts not sent: 25" in lines
    assert sum(x.startswith("Not sent:") for x in lines) == 20
    assert "and 5 more" in lines
    assert len(p["text"]) < 4096


def test_long_not_sent_rows_are_trimmed_to_150(rec):  # noqa: F811
    for i in range(25):
        ledger.append({"event": "alert_not_sent", "what": "fix_card", "verdict": "ALERT",
                       "receipt_id": f"{'w' * 215}/{i:04d}", "card_id": f"c{i}", "why": "x"})
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    print(p["text"][:400])
    lines = p["text"].splitlines()
    assert len(p["text"]) <= 4096
    assert lines[0].startswith("Daily summary for 2026-11-27")
    rows = [x for x in lines if x.startswith("Not sent:")]
    assert len(rows) == 20 and all(len(x) <= 150 for x in rows)
    assert "and 5 more" in lines


def test_exactly_twenty_not_sent_rows_have_no_more_line(rec):  # noqa: F811
    for i in range(20):
        ledger.append({"event": "alert_not_sent", "what": "alert", "receipt_id": f"w/{i}",
                       "verdict": "ALERT", "why": "x"})
    alert.daily_summary(DAY)
    (p,) = rec.payloads
    lines = p["text"].splitlines()
    assert sum(x.startswith("Not sent:") for x in lines) == 20
    assert not any("more" in x for x in lines)


def test_missed_summary_slot_after_2300_utc_shows_the_lagos_date(rec, monkeypatch):  # noqa: F811
    from pagelog.service import jobs
    monkeypatch.setattr(jobs, "_STOPPING", jobs.threading.Event())
    jobs._STOPPING.set()
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T23:30:00Z")  # 00:30 Lagos on the 28th
    jobs.run("slot", "summary", "pagelog-summary", ["summary"])
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:00Z")
    jobs.run("slot", "check", "pagelog-check", ["check", "--all"])
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T18:00:00Z")
    alert.daily_summary("2026-11-28")
    (p,) = rec.payloads
    print(p["text"])
    assert p["text"].splitlines()[-1] == "Earlier summary not sent: 2026-11-28"
