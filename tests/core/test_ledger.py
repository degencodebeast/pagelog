import multiprocessing

import pytest

from pagelog.core import ledger
from pagelog.core.interfaces import BudgetExhausted


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T12:00:00Z")


def test_append_adds_utc_and_lagos_day_and_read_filters_by_day(monkeypatch):
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T23:30:00Z")  # 00:30 next day in Lagos
    line = ledger.append({"event": "x"})
    assert line["day"] == "2026-11-28" and line["utc"].startswith("2026-11-27T23:30:00")
    assert ledger.read("2026-11-28") == [line] and ledger.read("2026-11-27") == []


def _worker(args):
    home, n = args
    import os
    os.environ["PAGELOG_HOME"] = home
    os.environ["PAGELOG_NOW"] = "2026-11-27T12:00:00Z"
    for i in range(n):
        ledger.append({"event": "p", "i": i, "pad": "x" * 2000})


def test_parallel_appends_do_not_interleave(tmp_path):
    with multiprocessing.get_context("spawn").Pool(4) as p:
        p.map(_worker, [(str(tmp_path), 25)] * 4)
    assert len(ledger.read("2026-11-27")) == 100  # every line parses


def test_reserve_stops_at_day_cap_with_resume_date():
    ledger.reserve(0.06, "a")
    ledger.reserve(0.04, "b")
    with pytest.raises(BudgetExhausted) as e:
        ledger.reserve(0.01, "c")
    assert str(e.value) == "budget exhausted, resumes on 2026-11-28"


def test_failed_check_counts_and_settle_frees_unused_hold():
    r = ledger.reserve(0.09, "fetch")
    with pytest.raises(BudgetExhausted):
        ledger.reserve(0.02, "next")
    ledger.settle(r, 0.00005)  # the real cost was small
    ledger.reserve(0.02, "next")
    r2 = ledger.reserve(0.05, "keeps hold")
    ledger.settle(r2, None)
    with pytest.raises(BudgetExhausted):
        ledger.reserve(0.05, "over")


def test_reservation_ignores_other_days(monkeypatch):
    ledger.reserve(0.10, "today")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T12:00:00Z")
    ledger.reserve(0.10, "tomorrow")


def test_month_stop(monkeypatch):
    for d in range(1, 30):  # 29 days at 0.10 = 2.90
        monkeypatch.setenv("PAGELOG_NOW", f"2026-11-{d:02d}T12:00:00Z")
        ledger.reserve(0.10, "d")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-30T12:00:00Z")
    ledger.reserve(0.10, "d")  # exactly 3.00
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-30T13:00:00Z")
    with pytest.raises(BudgetExhausted):
        ledger.reserve(0.0001, "d")  # day cap hit first
    # next day inside the same month cannot exist in Nov; use December 1 for a new month
    monkeypatch.setenv("PAGELOG_NOW", "2026-12-01T12:00:00Z")
    ledger.reserve(0.10, "new month")


def test_month_cap_message_names_first_of_next_month(monkeypatch):
    monkeypatch.setattr(ledger, "_caps", lambda: (1.0, 0.15))
    ledger.reserve(0.10, "a")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T12:00:00Z")
    with pytest.raises(BudgetExhausted) as e:
        ledger.reserve(0.10, "b")
    assert str(e.value) == "budget exhausted, resumes on 2026-12-01"


def test_negative_amounts_are_refused():
    with pytest.raises(ValueError):
        ledger.reserve(-5.0, "lift the cap")
    r = ledger.reserve(0.01, "ok")
    with pytest.raises(ValueError):
        ledger.settle(r, -1.0)
    with pytest.raises(ValueError):
        ledger.reserve(float("nan"), "nan")


def test_month_stop_message_wins_over_day_cap(monkeypatch):
    monkeypatch.setattr(ledger, "_caps", lambda: (0.10, 0.10))
    monkeypatch.setenv("PAGELOG_NOW", "2026-12-30T12:00:00Z")
    ledger.reserve(0.10, "a")
    with pytest.raises(BudgetExhausted) as e:
        ledger.reserve(0.01, "b")
    assert str(e.value) == "budget exhausted, resumes on 2027-01-01"


def test_broken_config_is_not_hidden(monkeypatch):
    from pagelog.core import interfaces

    def broken():
        raise ValueError("bad toml")

    monkeypatch.setattr(interfaces, "config_load", broken)
    with pytest.raises(ValueError):
        ledger.reserve(0.01, "a")
