import pytest

from pagelog.core import clock, rules


def test_fixed_clock_and_stamp(monkeypatch):
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T23:30:05+00:00")
    assert clock.stamp() == "20261127T233005Z"
    assert clock.lagos_day() == "2026-11-28"


def test_fixed_clock_needs_zone(monkeypatch):
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:00:00")
    with pytest.raises(ValueError):
        clock.now()


def test_rules_version_label():
    assert rules.VERSION
