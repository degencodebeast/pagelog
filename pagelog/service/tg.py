"""`/tg`: the Telegram webhook for the fix card buttons.

Order: secret header hash, `update_id` not seen before (recorded in `tg_seen.jsonl`), chat id,
then the card. Every tap is answered with the webhook-reply method `answerCallbackQuery` in the
200 body, so this route makes no outbound call and never sends a chat message.
Approve moves the card to `approved` and starts the approve job; Decline moves it to
`declined`. A repeat tap gets "already decided: <state>" and nothing else (TC52).

Source, Telegram Bot API (core.telegram.org/bots/api):
- "Making requests when getting updates": "If you're using webhooks, you can perform a request
  to the Bot API while sending an answer to the webhook. Use either application/json or ...
  response content type for passing parameters. Specify the method to be invoked in the method
  parameter of the request. It's not possible to know that such a request was successful or
  get its result."
- answerCallbackQuery (core.telegram.org/bots/api/methods/answercallbackquery):
  "callback_query_id | String | Yes | Unique identifier for the query to be answered";
  "text | String | Optional | Text of the notification. If not specified, nothing will be shown
  to the user, 0-200 characters."
- setWebhook (core.telegram.org/bots/api/methods/setwebhook): "secret_token ... A secret token to
  be sent in a header "X-Telegram-Bot-Api-Secret-Token" in every webhook request". Also: "In case
  of an unsuccessful request (a request with response HTTP status code different from `2XY`), we
  will repeat the request", so every well-formed update with the right secret gets a 200 here.
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from pagelog.core import home
from pagelog.core import interfaces as I
from pagelog.design.text import REPLY
from pagelog.service import jobs

SECRET = "tg"
HEADER = "X-Telegram-Bot-Api-Secret-Token"
_DATA = re.compile(r"(approve|decline):([0-9a-f]{16})")
_LOCK = threading.Lock()
NOT_STARTED = "Could not start. Tap Approve again."
NO_RETRY = "Could not start, and this card cannot be tried again."


def _seen_path():
    return home() / "tg_seen.jsonl"


def _seen(update_id: int) -> bool:
    p = _seen_path()
    with _LOCK:
        return p.exists() and update_id in {
            json.loads(x)["update_id"] for x in p.read_text().splitlines() if x.strip()}


def _record(update_id: int) -> None:
    """Called only after the update is handled, so a failed try can come again (N1)."""
    p = _seen_path()
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as fh:
            fh.write(json.dumps({"update_id": update_id}) + "\n")


def _answer(query_id: str, text: str | None = None) -> JSONResponse:
    body: dict[str, Any] = {"method": "answerCallbackQuery", "callback_query_id": query_id}
    if text:
        body["text"] = text
    return JSONResponse(body)


def _reopen(card_id: str, reason: str, why: str) -> bool:
    """Put an approved card back to `pending`, with one ledger line either way. Never after a
    PR attempt for the card (Q-13b-9 (a)): `release.open_pr` refuses a second try, so a reopen
    would only loop."""
    try:
        stop = "a PR was already attempted" if I.release_pr_attempted(card_id) else None
    except KeyError:  # an unknown or unreadable card (L-B)
        stop = "card unreadable"
    if stop:
        I.ledger_append({"event": "card_not_reopened", "card_id": card_id, "why": stop})
        return False
    try:
        I.cards_reopen(card_id, reason)
    except (ValueError, KeyError) as refused:  # for example an approved card past 24 hours
        I.ledger_append({"event": "card_not_reopened", "card_id": card_id, "why": why,
                         "refused": str(refused)[:200]})
        return False
    I.ledger_append({"event": "card_reopened", "card_id": card_id, "why": why})
    return True


def _approve(query_id: str, card_id: str) -> JSONResponse:
    """Start the approve job before answering, so a start failure can be told on the tap.
    The job (`pagelog approve --card`) calls `release.open_pr`, which sets the card `done` and
    sends the PR confirmation. Not started (Q-12-13): the card goes back to `pending` and the
    tap says so."""
    name = f"pagelog-approve-{card_id}-{I.clock_stamp().lower()}"  # one Task per attempt
    try:
        proc = jobs.start("approve_job", "approve", name, ["approve", "--card", card_id])
    except jobs.NotStarted as e:
        why = f"approve job not started ({e.reason}): {e}"[:200]
        # "missed" or "failed to start"
        return _answer(query_id, NOT_STARTED if _reopen(card_id, e.reason, why) else NO_RETRY)
    jobs.background(_approve_job, name, proc, card_id)  # not a BackgroundTask (D2)
    return _answer(query_id)


def _approve_job(name: str, proc: Any, card_id: str) -> None:
    """Q-12-22: a failed slot (non-zero exit, the time limit, a stop) reopens the card, so a
    second tap can try again. That is safe: `release.open_pr` resumes from the card's pin
    branch (Q-12-12) and never makes a second branch or PR. No message is sent; the card's
    buttons work again."""
    code = jobs.finish("approve_job", "approve", name, proc)
    if code != 0:
        _reopen(card_id, "job failed", f"approve job failed (exit {code})")


def _ignored(what: str) -> Response:
    """A request with the right secret always gets 200: Telegram resends any update whose
    answer is not 2XY, so a 4XX would bring the same bad update back again and again."""
    I.ledger_append({"event": "tg_ignored", "what": what})
    return Response(status_code=200)


async def tg(request: Request) -> Response:
    if not I.secrets_check(SECRET, request.headers.get(HEADER, "")):
        return Response(status_code=401)
    try:
        update = json.loads(await request.body())
    except (ValueError, RecursionError):
        return _ignored("body is not JSON")
    if not isinstance(update, dict):
        return _ignored(f"update is a JSON {type(update).__name__}, not an object")
    update_id = update.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool):
        return _ignored("update_id is missing or not an integer")
    if _seen(update_id):
        return Response(status_code=200)
    reply = await run_in_threadpool(_handle, update)  # an exception leaves the id unrecorded: Telegram's retry is handled
    _record(update_id)
    return reply


def _handle(update: dict[str, Any]) -> Response:
    query = update.get("callback_query")
    if not isinstance(query, dict) or not isinstance(query.get("id"), str):
        return Response(status_code=200)
    message = query.get("message")
    chat = message.get("chat") if isinstance(message, dict) else None
    chat = chat.get("id") if isinstance(chat, dict) else None
    chat_id = I.config_load().chat_id
    if not chat_id or str(chat) != str(chat_id):
        return Response(status_code=200)
    m = _DATA.fullmatch(str(query.get("data", "")))
    if not m:
        return _answer(query["id"])
    action, card_id = m.groups()
    try:
        I.cards_decide(card_id, "approved" if action == "approve" else "declined")
    except KeyError:
        return _answer(query["id"], "no such card")
    except ValueError as e:  # a repeat tap (TC52), or a pending card older than 24 hours
        state = I.cards_get(card_id).state
        return _answer(query["id"], f"already decided: {state}" if state != "pending" else str(e))
    I.ledger_append({"event": "card_tap", "card_id": card_id, "action": action})
    if action == "approve":
        return _approve(query["id"], card_id)
    return _answer(query["id"], REPLY["declined"])
