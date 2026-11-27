"""`/tg`: secret, `update_id`, chat id, card states, and TC52 (a repeat tap)."""
import itertools
import json

import pytest

from pagelog.core import cards, interfaces
from pagelog.design.text import REPLY

KEY = {"X-Telegram-Bot-Api-Secret-Token": "tg-secret-for-tests"}
CHAT = "CHAT-ID-77001"
_ids = itertools.count(1000)


def tap(client, data, chat=CHAT, update_id=None, headers=KEY):
    update = {"update_id": next(_ids) if update_id is None else update_id,
              "callback_query": {"id": "cq-1", "data": data,
                                 "message": {"message_id": 5, "chat": {"id": chat}}}}
    return client.post("/tg", content=json.dumps(update), headers=headers)


@pytest.fixture
def card(home):
    return cards.create("demo-pkg/20261127T090000Z", {"package": "demo-pkg"})


def test_wrong_secret_is_401_and_the_card_stays(client, card, ran):
    assert tap(client, f"decline:{card.id}", headers={}).status_code == 401
    assert tap(client, f"decline:{card.id}", headers={
        "X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 401
    assert cards.get(card.id).state == "pending"


def test_decline_sets_declined_and_answers_the_tap(client, card, ran, no_paid):
    r = tap(client, f"decline:{card.id}")
    assert r.status_code == 200
    assert r.json() == {"method": "answerCallbackQuery", "callback_query_id": "cq-1",
                        "text": REPLY["declined"]}
    assert cards.get(card.id).state == "declined"
    assert ran["args"] == []  # no PR job


def test_approve_sets_approved_and_starts_the_approve_job(client, card, ran, no_paid):
    r = tap(client, f"approve:{card.id}")
    assert r.json() == {"method": "answerCallbackQuery", "callback_query_id": "cq-1"}
    assert cards.get(card.id).state == "approved"
    assert ran["args"] == [["approve", "--card", card.id]]
    assert ran["holds"] == [f"pagelog-approve-{card.id}-20261127t100030z"]


@pytest.mark.parametrize("first,second,state", [
    ("decline", "approve", "declined"), ("decline", "decline", "declined"),
    ("approve", "approve", "approved"), ("approve", "decline", "approved")])
def test_tc52_repeat_tap_sends_nothing_and_says_already_decided(
        client, card, ran, no_paid, first, second, state):
    tap(client, f"{first}:{card.id}")
    jobs_before = list(ran["args"])
    r = tap(client, f"{second}:{card.id}")
    assert r.status_code == 200
    assert r.json() == {"method": "answerCallbackQuery", "callback_query_id": "cq-1",
                        "text": f"already decided: {state}"}
    assert cards.get(card.id).state == state
    assert ran["args"] == jobs_before


def test_a_repeated_update_id_is_ignored(client, card, ran):
    assert tap(client, f"approve:{card.id}", update_id=1).json()["method"] == "answerCallbackQuery"
    r = tap(client, f"decline:{card.id}", update_id=1)
    assert r.status_code == 200 and r.content == b""
    assert cards.get(card.id).state == "approved"
    assert ran["args"] == [["approve", "--card", card.id]]


def test_another_chat_is_ignored(client, card, ran):
    r = tap(client, f"approve:{card.id}", chat="someone-else")
    assert r.status_code == 200 and r.content == b""
    assert cards.get(card.id).state == "pending" and ran["args"] == []


def test_unknown_card_and_bad_data(client, ran, home):
    assert tap(client, "approve:0123456789abcdef").json()["text"] == "no such card"
    assert "text" not in tap(client, "rm -rf").json()
    assert ran["args"] == []


def test_a_message_update_is_ignored(client, ran):
    r = client.post("/tg", content=b'{"update_id": 5, "message": {"text": "hi"}}', headers=KEY)
    assert r.status_code == 200 and r.content == b""


def test_an_expired_card_is_not_approved(client, card, ran, monkeypatch):
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-29T10:00:30+00:00")
    r = tap(client, f"approve:{card.id}")
    assert r.json()["text"] == "card is older than 24 hours"
    assert cards.get(card.id).state == "pending" and ran["args"] == []


def test_no_reply_holds_the_chat_id(client, card, ran):
    for data in (f"approve:{card.id}", f"approve:{card.id}", "x"):
        assert CHAT not in tap(client, data).text
    assert all(CHAT not in json.dumps(x) for x in interfaces.ledger_read("2026-11-27"))


def test_a_failed_tap_is_not_recorded_so_the_retry_is_handled(home, card, ran, monkeypatch):
    from starlette.testclient import TestClient

    from pagelog.service import app as service_app
    c = TestClient(service_app.app, raise_server_exceptions=False)
    real = interfaces.cards_decide

    def broken(*a):
        raise OSError("disk full")
    monkeypatch.setattr(interfaces, "cards_decide", broken)
    assert tap(c, f"decline:{card.id}", update_id=77).status_code == 500
    monkeypatch.setattr(interfaces, "cards_decide", real)
    r = tap(c, f"decline:{card.id}", update_id=77)
    assert r.json()["text"] == REPLY["declined"] and cards.get(card.id).state == "declined"


@pytest.mark.parametrize("message", ["text", 5, ["x"], {"chat": "x"}])
def test_an_odd_message_field_is_ignored(client, card, ran, message):
    update = {"update_id": next(_ids), "callback_query": {
        "id": "q", "data": f"approve:{card.id}", "message": message}}
    r = client.post("/tg", content=json.dumps(update), headers=KEY)
    assert r.status_code == 200 and r.content == b""
    assert cards.get(card.id).state == "pending"


@pytest.mark.parametrize("body,what", [
    (b"not json", "body is not JSON"),
    (b"[1]", "update is a JSON list, not an object"),
    (b'"x"', "update is a JSON str, not an object"),
    (b"{}", "update_id is missing or not an integer"),
    (b'{"update_id": "1"}', "update_id is missing or not an integer"),
    (b'{"update_id": true}', "update_id is missing or not an integer")])
def test_a_bad_update_with_the_right_secret_is_200_and_logged(client, ran, body, what):
    """Telegram resends an update whose answer is not 2XY; only a bad secret gets 401."""
    r = client.post("/tg", content=body, headers=KEY)
    assert r.status_code == 200 and r.content == b""
    lines = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "tg_ignored"]
    assert [x["what"] for x in lines] == [what]
    assert client.post("/tg", content=body).status_code == 401


REASONS = {"hold_fails": "missed", "spawn_fails": "failed to start"}


@pytest.fixture
def reopen(monkeypatch):
    """Spy on the real `cards_reopen` (ticket 05j): calls that went through."""
    calls = []
    real = interfaces.cards_reopen

    def spy(card_id, reason):
        card = real(card_id, reason)
        calls.append((card_id, reason))
        return card
    monkeypatch.setattr(interfaces, "cards_reopen", spy)
    return calls


@pytest.mark.parametrize("fail", ["hold_fails", "spawn_fails"])
def test_an_approve_job_that_does_not_start_reopens_the_card(client, card, ran, reopen, fail):
    """Q-12-13: the real `cards_reopen` moves approved back to pending."""
    ran[fail] = True
    r = tap(client, f"approve:{card.id}")
    assert r.json()["text"] == "Could not start. Tap Approve again."
    assert reopen == [(card.id, REASONS[fail])]
    logged = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "card_reopened"]
    assert logged[0]["card_id"] == card.id
    assert logged[0]["why"].startswith(f"approve job not started ({REASONS[fail]}): ")
    assert cards.get(card.id).state == "pending" and ran["args"] == []
    status = [x["status"] for x in interfaces.ledger_read("2026-11-27") if x.get("job") == "approve"]
    assert status == (["missed"] if fail == "hold_fails" else ["failed"])
    if fail == "spawn_fails":
        assert ran["released"] == [f"pagelog-approve-{card.id}-20261127t100030z"]
    ran[fail] = False
    r = tap(client, f"approve:{card.id}")  # the second tap works
    assert "text" not in r.json() and ran["args"] == [["approve", "--card", card.id]]


def test_a_card_that_cannot_reopen_gets_a_plain_answer_and_200(client, card, ran, reopen,
                                                               monkeypatch):
    """Approved at 23:59 of its 24 hours, the start fails, and reopen refuses the old card."""
    from pagelog.service import jobs
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:25+00:00")  # 5 s before 24 hours

    def slow_failed_hold(name):  # the Task API call takes 10 s, then fails
        monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:35+00:00")
        raise OSError("Tasks API timed out")
    monkeypatch.setattr(jobs, "HOLD", slow_failed_hold)
    r = tap(client, f"approve:{card.id}", update_id=4242)
    assert r.status_code == 200
    assert r.json()["text"] == "Could not start, and this card cannot be tried again."
    lines = [x for x in interfaces.ledger_read("2026-11-28") if x["event"] == "card_not_reopened"]
    assert lines[0]["card_id"] == card.id and "older than 24 hours" in lines[0]["refused"]
    assert cards.get(card.id).state == "approved" and reopen == []
    r = tap(client, f"approve:{card.id}", update_id=4242)  # recorded: the resend gets nothing
    assert r.status_code == 200 and r.content == b""


def test_each_approve_attempt_has_its_own_task_name(client, card, ran, monkeypatch):
    ran["hold_fails"] = True
    monkeypatch.setattr(interfaces, "cards_reopen", lambda card_id, reason: cards._write(
        cards.Card(**{**cards.asdict(cards.get(card_id)), "state": "pending"})))
    names = []
    from pagelog.service import jobs

    def hold(name):
        names.append(name)
        raise OSError("409")
    monkeypatch.setattr(jobs, "HOLD", hold)
    tap(client, f"approve:{card.id}")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:00:41+00:00")
    tap(client, f"approve:{card.id}")
    assert len(set(names)) == 2 and all(n.startswith(f"pagelog-approve-{card.id}-") for n in names)


def test_a_deeply_nested_body_is_ignored_not_500(client, ran):
    r = client.post("/tg", content=b"[" * 60000, headers=KEY)
    assert r.status_code == 200
    assert [x["what"] for x in interfaces.ledger_read("2026-11-27")
            if x["event"] == "tg_ignored"] == ["body is not JSON"]
