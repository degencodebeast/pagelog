"""Telegram alerts, fix cards, PR confirmations and the daily summary.

Every message goes out through the gateway's `custom_api` connection (the Telegram Bot API)
as plain text with the link preview off. The chat id comes from the private config and never
goes into a ledger line, an exception or a return value.

G32: a message is sent before its receipt is written; `send` and `fix_card` return the message
id and Telegram's server `date` (Unix seconds, as Telegram gives it), and the caller puts them
in its receipt. No function here changes the caller's receipt (TC54).

This module is the only writer of `alert_not_sent` ledger lines: one per failed send, never
retried.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pagelog.alert import templates
from pagelog.core import interfaces as I
from pagelog.core.interfaces import CardSent, GatewayError, Receipt, Unknown

SENT_AT_ONCE = ("ALERT", "UNKNOWN")  # REVIEW waits for the daily summary
SUMMARY_HOUR = 19  # Lagos time; the summary of `day` covers 19:00 the day before to 19:00
_LAGOS = ZoneInfo("Africa/Lagos")
_INVESTIGATION_KEYS =("receipt", "found", "plan")


def _telegram(text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
    """One sendMessage call, no retry. Returns {"message_id", "date"} from Telegram's reply."""
    chat_id = I.config_load().chat_id
    if not chat_id:
        raise Unknown("no chat id in the config: message not sent")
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
    """TC15: the first 16 hex of file_sha256 whenever the check saved a copy, whatever the
    verdict. None only for a receipt with no copy. A page or package receipt must have it."""
    value = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
    if value:
        return value[:16]
    if r.get("kind") in ("page", "package"):
        raise ValueError(f"{r.get('id')}: a {r.get('kind')} receipt needs hashes.file_sha256")
    return None


def _sent(event: str, text: str, line: dict[str, Any],
          markup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send, then one ledger line either way. A failure is logged and raised again."""
    try:
        msg = _telegram(text, markup)
    except GatewayError as e:
        I.ledger_append({"event": "alert_not_sent", "what": event, **line, "why": str(e)})
        raise
    I.ledger_append({"event": event, **line, **msg})
    return msg


def send(result: Receipt) -> dict[str, Any]:
    """Send an ALERT or UNKNOWN for a receipt that is not written yet.

    Returns {"message_id", "date", "prefix", "prefix_of"}: the receipt's `alert` field.
    A check with a saved copy carries its prefix, UNKNOWN or not; a receipt with no copy says
    "no copy" and gets prefix and prefix_of None (TC15, TC50). A send failure writes an
    `alert_not_sent` ledger line and raises the gateway error; it is never retried."""
    if result.get("verdict") not in SENT_AT_ONCE:
        raise ValueError(f"{result.get('verdict')} is not sent at once")
    prefix = _prefix(result)
    text = templates.alert(result, prefix)
    msg = _sent("alert", text, {"receipt_id": result.get("id"), "verdict": result["verdict"],
                                "prefix": prefix})
    return {**msg, "prefix": prefix, "prefix_of": "file_sha256" if prefix else None}


def fix_card(investigation: dict[str, Any]) -> CardSent:
    """Create a `pending` card and send it with Approve and Decline.

    `investigation` needs three keys (a missing one raises ValueError before any write):
      "receipt": the package check receipt (read only: id, hashes.file_sha256, package,
                 refusals, cost, replay);
      "found":   one line of what the agent found (free text: trimmed to one capped line);
      "plan":    the PR plan stored on the card;
      "stop":    optional, the reason the agent run stopped (agent.investigate's "stop").
    Returns CardSent(card, message_id, date). The caller writes those, the card id and the
    prefix (first 16 hex of file_sha256, prefix_of "file_sha256") into its receipt; this
    function never changes the receipt. Callback data holds only the action and the card id.
    A failed send writes an `alert_not_sent` line with the card id and raises; the card stays
    `pending` and expires after 24 hours."""
    missing = [k for k in _INVESTIGATION_KEYS if k not in investigation]
    if missing:
        raise ValueError(f"fix_card: investigation is missing {', '.join(missing)}")
    r = investigation["receipt"]
    prefix = _prefix(r)
    text = templates.fix_card(r, investigation["found"], prefix,   # before the card exists
                              investigation.get("stop"))
    card = I.cards_create(r["id"], investigation["plan"])
    markup = {"inline_keyboard": [[
        {"text": templates.APPROVE, "callback_data": f"approve:{card.id}"},
        {"text": templates.DECLINE, "callback_data": f"decline:{card.id}"},
    ]]}
    msg = _sent("fix_card", text, {"receipt_id": r["id"], "verdict": r.get("verdict"),
                                   "card_id": card.id, "prefix": prefix}, markup)
    return CardSent(card=card, message_id=msg["message_id"], date=msg["date"])


def confirm_pr(pr_url: str) -> None:
    _sent("confirm_pr", templates.confirm_pr(pr_url), {})


def should_send_summary(reviews: list[Any], not_sent: list[Any], missed: list[Any],
                        skipped: list[Any]) -> bool:
    """Q17: send when the window holds a REVIEW, an alert not sent, a missed check or a check
    skipped at the budget cap. A quiet day sends nothing."""
    return bool(reviews or not_sent or missed or skipped)


def _review_receipt(line: dict[str, Any]) -> dict[str, Any]:
    """The cached receipt for a REVIEW ledger line, or the line itself when it is not cached."""
    watch, _, stamp = (line.get("id") or "").partition("/")
    try:
        return I.receipt_load(I.store_read_cache(watch, f"{stamp}.json"))
    except (OSError, ValueError):
        return {"id": line.get("id"), "watch": watch or None}


def _window(day: str) -> list[dict[str, Any]]:
    """Ledger lines from 19:00 Lagos of the day before `day` up to 19:00 Lagos of `day`."""
    hi = datetime.fromisoformat(day).replace(hour=SUMMARY_HOUR, tzinfo=_LAGOS)
    lo = hi - timedelta(days=1)
    lines = I.ledger_read(lo.date().isoformat()) + I.ledger_read(day)
    return [e for e in lines if lo <= datetime.fromisoformat(e["utc"]) < hi]


def _lagos_day(line: dict[str, Any]) -> str:
    return datetime.fromisoformat(line["utc"]).astimezone(_LAGOS).date().isoformat()


def daily_summary(day: str) -> None:
    """The 19:00 Lagos summary for `day` (`YYYY-MM-DD`), read from the ledger for the 24 hours
    before 19:00 Lagos of `day`. It is sent when the window holds a REVIEW receipt, an
    `alert_not_sent` line, a missed check slot or a `check_skipped` line (Q17); else it logs
    `summary` sent false. A failed summary send (`alert_not_sent` for the summary, or a missed
    summary slot) is no trigger and not counted: the text names it as "earlier summary not
    sent: <day>" (a missed slot has no `day`, so the Lagos date of its `utc` is used)."""
    lines = _window(day)
    reviews = [_review_receipt(e) for e in lines
               if e.get("event") == "receipt" and e.get("verdict") == "REVIEW"]
    not_sent = [e for e in lines
                if e.get("event") == "alert_not_sent" and e.get("what") != "summary"]
    earlier = [e for e in lines
               if e.get("event") == "alert_not_sent" and e.get("what") == "summary"]
    earlier += [{"day": _lagos_day(e)} for e in lines
                if e.get("event") == "slot" and e.get("status") == "missed"
                and e.get("job") == "summary"]
    missed = [e for e in lines if e.get("event") == "slot" and e.get("status") == "missed"
              and e.get("job") == "check"]
    skipped = [e for e in lines if e.get("event") == "check_skipped"]
    failed = sum(1 for e in lines if e.get("event") == "check_failed")
    if not should_send_summary(reviews, not_sent, missed, skipped):
        I.ledger_append({"event": "summary", "day": day, "sent": False, "why": "summary empty"})
        return None
    text = templates.summary(day, reviews, not_sent, failed, len(missed), len(skipped), earlier)
    _sent("summary", text, {"day": day})
    return None
