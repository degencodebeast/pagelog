"""`/tg`: the Telegram webhook for the fix card buttons.

Order: secret header hash, `update_id` not seen before (recorded in `tg_seen.jsonl`), chat id,
then the card. Every tap is answered with the webhook-reply method `answerCallbackQuery` in the
200 body, so this route makes no outbound call and never sends a chat message.
Approve moves the card to `approved` and starts the approve job; Decline moves it to
`declined`. A repeat tap gets "already decided: <state>" and nothing else (TC52).
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any

from starlette.background import BackgroundTask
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


def _seen_path():
    return home() / "tg_seen.jsonl"


def _first_time(update_id: int) -> bool:
    """Record the id; False when it was seen before."""
    p = _seen_path()
    with _LOCK:
        seen = {json.loads(x)["update_id"] for x in p.read_text().splitlines() if x.strip()} \
            if p.exists() else set()
        if update_id in seen:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as fh:
            fh.write(json.dumps({"update_id": update_id}) + "\n")
        return True


def _answer(query_id: str, text: str | None = None,
            background: BackgroundTask | None = None) -> JSONResponse:
    body: dict[str, Any] = {"method": "answerCallbackQuery", "callback_query_id": query_id}
    if text:
        body["text"] = text
    return JSONResponse(body, background=background)


def _approve(card_id: str) -> BackgroundTask:
    """Ticket 13b wires the PR confirmation; the job calls `release.open_pr` through the CLI."""
    return BackgroundTask(jobs.run, "approve_job", "approve", f"pagelog-approve-{card_id}",
                          ["approve", "--card", card_id])


async def tg(request: Request) -> Response:
    if not I.secrets_check(SECRET, request.headers.get(HEADER, "")):
        return Response(status_code=401)
    try:
        update = json.loads(await request.body())
        update_id = update["update_id"]
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return Response(status_code=400)
    if not _first_time(update_id):
        return Response(status_code=200)
    query = update.get("callback_query")
    if not isinstance(query, dict) or not isinstance(query.get("id"), str):
        return Response(status_code=200)
    chat = ((query.get("message") or {}).get("chat") or {}).get("id")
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
        return _answer(query["id"], background=_approve(card_id))
    return _answer(query["id"], REPLY["declined"])
