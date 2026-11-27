"""08c: the daily summary counts the day's check_failed ledger lines (Q-07d-2 B)."""
from pagelog import alert
from pagelog.core import ledger, receipt

from test_alert import page_receipt, rec  # noqa: F401


def _failed(watch):
    ledger.append({"event": "check_failed", "watch": watch, "what": "ReadTimeout"})


def test_summary_counts_failed_checks(rec):  # noqa: F811
    receipt.write(page_receipt("REVIEW"))
    _failed("a")
    _failed("b")
    alert.daily_summary("2026-11-27")
    (p,) = rec.payloads
    assert "checks failed: 2" in p["text"].splitlines()


def test_summary_hides_failed_line_when_none(rec):  # noqa: F811
    receipt.write(page_receipt("REVIEW"))
    alert.daily_summary("2026-11-27")
    assert "checks failed" not in rec.payloads[0]["text"]


def test_failed_checks_alone_do_not_send_summary(rec):  # noqa: F811
    _failed("a")
    alert.daily_summary("2026-11-27")
    assert rec.payloads == []
