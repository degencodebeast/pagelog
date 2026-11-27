import pytest

from pagelog.core import cards, receipt, store
from pagelog.core import interfaces as I

PKG = "left-pad"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T12:00:00Z")
    monkeypatch.setattr(store, "BOX", store.MemoryBox())


def _card():
    return cards.create("r", {"package": PKG})


def _attempt(card_id, stamp):
    r = receipt.new("approve", PKG, stamp=stamp,
                    tool_calls=[{"tool": "pr_attempt", "card_id": card_id}])
    receipt.write(r)


def test_true_after_an_attempt():
    c = _card()
    _attempt(c.id, "20261127T120000Z")
    assert I.release_pr_attempted(c.id) is True


def test_false_for_a_new_card():
    assert I.release_pr_attempted(_card().id) is False


def test_false_for_another_cards_attempt():
    a, b = _card(), _card()
    _attempt(a.id, "20261127T120000Z")
    assert I.release_pr_attempted(b.id) is False


def test_unknown_card_raises_key_error():
    with pytest.raises(KeyError):
        I.release_pr_attempted("0123456789abcdef")


def test_unreadable_card_raises_key_error(tmp_path):
    c = _card()
    (tmp_path / "cards" / f"{c.id}.json").write_text("{not json")
    with pytest.raises(KeyError):
        I.release_pr_attempted(c.id)
