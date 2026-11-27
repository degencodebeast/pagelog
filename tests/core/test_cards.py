from datetime import datetime, timedelta, timezone

import pytest

from pagelog.core import cards

T0 = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    box = {"t": T0}
    monkeypatch.setattr(cards, "_now", lambda: box["t"])
    return box


def test_create_get(clock):
    c = cards.create("w/20261127T090000Z", {"pin": "1.0.0"})
    assert c.state == "pending" and c.decided_utc is None
    assert cards.get(c.id) == c


def test_ids_are_unique_and_bad_ids_unknown(clock):
    assert cards.create("r", {}).id != cards.create("r", {}).id
    with pytest.raises(KeyError):
        cards.get("../../etc/passwd")
    with pytest.raises(KeyError):
        cards.get("0123456789abcdef")


def test_approve_then_done(clock):
    c = cards.create("r", {})
    assert cards.decide(c.id, "approved").state == "approved"
    assert cards.decide(c.id, "done").state == "done"


def test_second_decide_changes_nothing(clock):
    c = cards.create("r", {})
    first = cards.decide(c.id, "declined")
    with pytest.raises(ValueError):
        cards.decide(c.id, "approved")
    with pytest.raises(ValueError):
        cards.decide(c.id, "declined")
    assert cards.get(c.id) == first


def test_done_is_final(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "done")
    with pytest.raises(ValueError):
        cards.decide(c.id, "approved")


def test_age_limit(clock):
    c = cards.create("r", {})
    clock["t"] = T0 + timedelta(hours=24, seconds=1)
    with pytest.raises(ValueError):
        cards.decide(c.id, "approved")
    assert cards.get(c.id).state == "pending"
    clock["t"] = T0 + timedelta(hours=24)
    assert cards.decide(c.id, "approved").state == "approved"


def test_done_after_24h_is_allowed_once_approved(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    clock["t"] = T0 + timedelta(hours=30)
    assert cards.decide(c.id, "done").state == "done"


def test_corrupt_card_is_keyerror_and_unknown_makes_no_lock(clock, tmp_path):
    (tmp_path / "cards").mkdir()
    (tmp_path / "cards" / "0123456789abcdef.json").write_text("{not json")
    with pytest.raises(KeyError):
        cards.get("0123456789abcdef")
    with pytest.raises(KeyError):
        cards.decide("fedcba9876543210", "approved")
    assert not (tmp_path / "cards" / "fedcba9876543210.lock").exists()
