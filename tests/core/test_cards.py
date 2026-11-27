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


def test_reopen_then_approve_again(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    back = cards.reopen(c.id, "failed to start")
    assert back.state == "pending" and back.decided_utc is None
    assert cards.get(c.id) == back
    assert cards.decide(c.id, "approved").state == "approved"


def test_reopen_job_failed(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    back = cards.reopen(c.id, "job failed")
    assert back.state == "pending" and back.decided_utc is None
    assert cards.decide(c.id, "approved").state == "approved"


@pytest.mark.parametrize("state", ["pending", "declined", "done"])
def test_reopen_job_failed_refuses_other_states(clock, tmp_path, state):
    c = cards.create("r", {})
    if state != "pending":
        cards.decide(c.id, state)
    f = tmp_path / "cards" / f"{c.id}.json"
    before = f.read_bytes()
    with pytest.raises(ValueError):
        cards.reopen(c.id, "job failed")
    assert f.read_bytes() == before


@pytest.mark.parametrize("state", ["pending", "declined", "done"])
def test_reopen_refuses_other_states(clock, tmp_path, state):
    c = cards.create("r", {})
    if state != "pending":
        cards.decide(c.id, state)
    f = tmp_path / "cards" / f"{c.id}.json"
    before = f.read_bytes()
    with pytest.raises(ValueError):
        cards.reopen(c.id, "missed")
    assert f.read_bytes() == before


def test_reopen_bad_reason_and_unknown_card(clock, tmp_path):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    f = tmp_path / "cards" / f"{c.id}.json"
    before = f.read_bytes()
    with pytest.raises(ValueError):
        cards.reopen(c.id, "because")
    with pytest.raises(ValueError):
        cards.reopen(c.id, "job failed ")
    assert f.read_bytes() == before
    with pytest.raises(KeyError):
        cards.reopen("0123456789abcdef", "missed")


def test_reopen_expired_card_refuses(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    clock["t"] = T0 + timedelta(hours=25)
    with pytest.raises(ValueError):
        cards.reopen(c.id, "missed")
    assert cards.get(c.id).state == "approved"


def _held(first, second, monkeypatch):
    """Block `first` inside the locked write, start `second`, and count the card reads that
    `second` makes before `first` finishes. Only the read before the lock is allowed."""
    import threading
    import time
    entered, release = threading.Event(), threading.Event()
    real_write, real_read = cards._write, cards._read
    second_reads = []

    def slow_write(card):
        if threading.current_thread().name == "first":
            entered.set()
            assert release.wait(5)
        real_write(card)

    def spy_read(card_id):
        if threading.current_thread().name == "second":
            second_reads.append(card_id)
        return real_read(card_id)

    monkeypatch.setattr(cards, "_write", slow_write)
    monkeypatch.setattr(cards, "_read", spy_read)
    out = {}

    def run(name, call):
        try:
            out[name] = call().state
        except ValueError as e:
            out[name] = f"refused: {e}"

    a = threading.Thread(target=run, args=("first", first), name="first")
    a.start()
    assert entered.wait(5)
    b = threading.Thread(target=run, args=("second", second), name="second")
    b.start()
    time.sleep(0.3)
    reads_while_held = len(second_reads)
    still_running = b.is_alive()
    release.set()
    a.join()
    b.join()
    return out, reads_while_held, still_running


def _approved(clock):
    c = cards.create("r", {})
    cards.decide(c.id, "approved")
    return c


def test_decide_waits_for_reopen_lock(clock, monkeypatch):
    c = _approved(clock)
    out, reads, running = _held(lambda: cards.reopen(c.id, "missed"),
                                lambda: cards.decide(c.id, "done"), monkeypatch)
    assert running and reads == 1
    assert out == {"first": "pending", "second": "done"}
    assert cards.get(c.id).state == "done"


def test_reopen_waits_for_decide_lock(clock, monkeypatch):
    c = _approved(clock)
    out, reads, running = _held(lambda: cards.decide(c.id, "done"),
                                lambda: cards.reopen(c.id, "missed"), monkeypatch)
    assert running and reads == 1
    assert out["first"] == "done" and out["second"].startswith("refused")
    assert cards.get(c.id).state == "done"


def test_second_reopen_waits_and_is_refused(clock, monkeypatch):
    c = _approved(clock)
    out, reads, running = _held(lambda: cards.reopen(c.id, "missed"),
                                lambda: cards.reopen(c.id, "missed"), monkeypatch)
    assert running and reads == 1
    assert out["first"] == "pending" and out["second"].startswith("refused")
