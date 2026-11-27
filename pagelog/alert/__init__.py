"""Telegram alerts, fix cards, PR confirmations and the daily summary.

Every message goes out through the gateway's `custom_api` connection (the Telegram Bot API)
as plain text with the link preview off. The chat id comes from the private config and never
goes into a ledger line, an exception or a return value.

G32: a check's alert is sent before its receipt is written; `send` returns the message id and
Telegram's server `date` (Unix seconds, as Telegram gives it) for the caller to put in the
receipt's `alert` field.
"""
from __future__ import annotations

import json
from typing import Any

from pagelog.alert import templates
from pagelog.core import interfaces as I
from pagelog.core.interfaces import Card, GatewayError, Receipt, Unknown

MAX_TEXT = 4096  # Telegram's limit for one message
SENT_AT_ONCE = ("ALERT", "UNKNOWN")  # REVIEW waits for the daily summary


def _telegram(text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
    """One sendMessage call, no retry. Returns {"message_id", "date"} from Telegram's reply."""
    chat_id = I.config_load().chat_id
    if not chat_id:
        raise Unknown("no chat id in the config: message not sent")
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT - 40] + "\n(cut; the full list is in the ledger)"
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text,
                               "link_preview_options": {"is_disabled": True}}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    base = I.gateway_urls().get("custom_api")
    if base is None:
        raise Unknown("no custom_api connection for Telegram (no retry)")
    r = I.gateway_call("POST", f"{base}/sendMessage", json.dumps(payload).encode(),
                       {"Content-Type": "application/json"}, timeout=30)
    try:
        reply = json.loads(r.body)
        if reply.get("ok") is not True:
            raise Unknown(f"Telegram ok={reply.get('ok')!r}, error_code "
                          f"{reply.get('error_code')!r} (no retry)")
        return {"message_id": reply["result"]["message_id"], "date": reply["result"]["date"]}
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise Unknown("Telegram reply has an unexpected shape (no retry)") from e


def _prefix(r: Receipt) -> str | None:
    """TC15: the first 16 hex of file_sha256 for a check with a copy; None with no copy."""
    if r.get("kind") not in ("page", "package"):
        return None
    value = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
    if not value:
        raise ValueError(f"{r.get('id')}: a {r.get('kind')} receipt needs hashes.file_sha256")
    return value[:16]


def _sent(r: Receipt, event: str, prefix: str | None, text: str,
          markup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send, then one ledger line either way. A failure is logged and raised again."""
    try:
        msg = _telegram(text, markup)
    except GatewayError as e:
        I.ledger_append({"event": "alert_not_sent", "what": event, "receipt_id": r.get("id"),
                         "verdict": r.get("verdict"), "why": str(e)})
        raise
    alert = {**msg, "prefix": prefix, "prefix_of": "file_sha256" if prefix else None}
    I.ledger_append({"event": event, "receipt_id": r.get("id"), "verdict": r.get("verdict"),
                     **alert})
    return alert


def send(result: Receipt) -> dict[str, Any]:
    """Send an ALERT or UNKNOWN for a receipt that is not written yet.

    Returns {"message_id", "date", "prefix", "prefix_of"}: the receipt's `alert` field.
    UNKNOWN (no copy): prefix and prefix_of are None (TC50). A send failure writes an
    `alert_not_sent` ledger line and raises the gateway error; it is never retried."""
    if result.get("verdict") not in SENT_AT_ONCE:
        raise ValueError(f"{result.get('verdict')} is not sent at once")
    prefix = None if result["verdict"] == "UNKNOWN" else _prefix(result)
    return _sent(result, "alert", prefix, templates.alert(result, prefix))


def fix_card(investigation: dict[str, Any]) -> Card:
    """Create a `pending` card and send it with Approve and Decline.

    `investigation` needs three keys (a missing one raises ValueError before any write):
      "receipt": the package check receipt (kind `package`, with hashes.file_sha256 and a
                 `package` object), NOT written yet;
      "found":   one line of what the agent found;
      "plan":    the PR plan stored on the card.
    After the send, this function changes the receipt IN PLACE:
      receipt["alert"] = {"message_id", "date" (Telegram's server date), "prefix" (first 16
                          hex of file_sha256), "prefix_of": "file_sha256"}
      receipt["package"]["card_id"] = the new card's id
    The caller writes the receipt only after this returns (G32). A failed send writes an
    `alert_not_sent` ledger line, leaves the receipt unchanged and raises.
    Callback data holds only the action and the one-time card id."""
    missing = sorted({"receipt", "found", "plan"} - set(investigation))
    if missing:
        raise ValueError(f"fix_card: investigation is missing {', '.join(missing)}")
    r = investigation["receipt"]
    prefix = _prefix(r)
    card = I.cards_create(r["id"], investigation["plan"])
    markup = {"inline_keyboard": [[
        {"text": templates.APPROVE, "callback_data": f"approve:{card.id}"},
        {"text": templates.DECLINE, "callback_data": f"decline:{card.id}"},
    ]]}
    text = templates.fix_card(r, investigation.get("found") or "", prefix)
    r["alert"] = _sent(r, "fix_card", prefix, text, markup)
    r["package"] = {**(r.get("package") or {}), "card_id": card.id}
    return card


def confirm_pr(pr_url: str) -> None:
    _sent({"id": None, "verdict": None}, "confirm_pr", None, templates.confirm_pr(pr_url))


def should_send_summary(reviews: list[Any], not_sent: list[Any]) -> bool:
    """Q17 (open): the spec sends the summary only on a day with at least one REVIEW.
    The wiring rule would be `bool(reviews or not_sent)` (plus missed slots)."""
    return bool(reviews)


def _review_receipt(line: dict[str, Any]) -> dict[str, Any]:
    """The cached receipt for a REVIEW ledger line, or the line itself when it is not cached."""
    watch, _, stamp = (line.get("id") or "").partition("/")
    try:
        return I.receipt_load(I.store_read_cache(watch, f"{stamp}.json"))
    except (OSError, ValueError):
        return {"id": line.get("id"), "watch": watch or None}


def daily_summary(day: str) -> None:
    """The 19:00 Lagos summary of one day (`YYYY-MM-DD`), read from the ledger."""
    lines = I.ledger_read(day)
    reviews = [_review_receipt(e) for e in lines
               if e.get("event") == "receipt" and e.get("verdict") == "REVIEW"]
    not_sent = [e for e in lines if e.get("event") == "alert_not_sent"]
    if not should_send_summary(reviews, not_sent):
        I.ledger_append({"event": "summary", "day": day, "sent": False, "why": "summary empty"})
        return None
    text = templates.summary(day, reviews, not_sent)
    _sent({"id": None, "verdict": None}, "summary", None, text)
    return None
