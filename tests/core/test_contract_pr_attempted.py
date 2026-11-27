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


def test_attempt_not_first_tool_call_is_false():
    c = _card()
    r = receipt.new("approve", PKG, stamp="20261127T120000Z",
                    tool_calls=[{"tool": "other"}, {"tool": "pr_attempt", "card_id": c.id}])
    receipt.write(r)
    assert I.release_pr_attempted(c.id) is False


def test_match_only_in_a_copy_json_file_is_false(tmp_path):
    c = _card()
    _attempt(c.id, "20261127T120000Z")
    d = tmp_path / "cache" / PKG
    f = next(d.glob("*.json"))
    f.rename(d / "20261127T120000Z.copy.json")
    assert I.release_pr_attempted(c.id) is False


def test_missing_cache_dir_is_false(tmp_path):
    c = _card()
    assert not (tmp_path / "cache" / PKG).exists()
    assert I.release_pr_attempted(c.id) is False


def _cache_file(tmp_path, text):
    d = tmp_path / "cache" / PKG
    d.mkdir(parents=True)
    (d / "20261127T120000Z.json").write_text(text)


@pytest.mark.parametrize("text", ["[]", "5", "[1]", "null"])
def test_odd_cache_file_raises_key_error(tmp_path, text):
    c = _card()
    _cache_file(tmp_path, text)
    with pytest.raises(KeyError):
        I.release_pr_attempted(c.id)


@pytest.mark.parametrize("calls", [[None], "x"])
def test_odd_tool_calls_raises_key_error(calls):
    c = _card()
    r = receipt.new("approve", PKG, stamp="20261127T120000Z")
    r["tool_calls"] = calls
    store.save_receipt(PKG, r["stamp"], receipt.to_bytes(r))
    with pytest.raises(KeyError):
        I.release_pr_attempted(c.id)


@pytest.mark.parametrize("plan", [{"package": "@@@"}, {"package": None}, {}])
def test_odd_plan_raises_key_error(plan):
    with pytest.raises(KeyError):
        I.release_pr_attempted(cards.create("r", plan).id)
