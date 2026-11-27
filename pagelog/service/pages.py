"""Server-rendered HTML for `/`, `/verify` and the error pages. No JavaScript.

Words come from `pagelog.design.text.PAGE`, classes from `pagelog/design/pagelog.css`. Every
value from a receipt is escaped. No page reads or shows the chat id.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any

from pagelog.design.text import PAGE, cost_name

VERDICT_CLASS = {"ALERT": "v-alert", "REVIEW": "v-review", "IGNORED": "v-ignored",
                 "NO CHANGE": "v-nochange", "FIRST COPY": "v-nochange", "UNKNOWN": "v-unknown"}
RESULT_CLASS = {"PASS": "r-pass", "MISMATCH": "r-mismatch", "RULES CHANGED": "r-rules",
                "RECORD ONLY": "r-record"}


def e(x: Any) -> str:
    return escape("" if x is None else str(x))


def usd(x: Any) -> str:
    """At least four decimals, as the design shows costs."""
    s = f"{float(x or 0):.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(4, '0')}"


def _doc(title: str, header: str, main: str) -> str:
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
            f"<title>{e(title)}</title>\n<link rel=\"stylesheet\" href=\"/pagelog.css\">\n"
            f"</head>\n<body>\n{header}\n<div class=\"stripe\"></div>\n<main>\n{main}\n</main>\n"
            f"<footer>{e(PAGE['footer'])}</footer>\n</body>\n</html>\n")


def _slim() -> str:
    return (f"<header class=\"head slim on-blue\"><div class=\"name\"><a href=\"/\">"
            f"{e(PAGE['name'])}</a></div></header>")


def _sample(on: bool) -> str:
    return f"<span class=\"sample\">{e(PAGE['sample'])}</span>" if on else ""


def _utc(stamp: str | None) -> str:
    try:
        t = datetime.strptime(stamp or "", "%Y%m%dT%H%M%SZ")
    except ValueError:
        return e(stamp)
    return e(PAGE["time"].format(utc=t.strftime("%Y-%m-%d %H:%M")))


def _alert_time(r: dict[str, Any]) -> tuple[str, str] | None:
    """(date, time) of Telegram's server `date` for a sent alert, else None."""
    d = (r.get("alert") or {}).get("date")
    if not isinstance(d, (int, float)) or isinstance(d, bool):
        return None
    t = datetime.fromtimestamp(d, tz=timezone.utc)
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M:%S")


def _file_hash(r: dict[str, Any]) -> str | None:
    return ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")


def _ring_words(text: str, width: int = 12) -> str:
    lines: list[str] = []
    for w in text.split():
        if lines and len(lines[-1]) + 1 + len(w) <= width:
            lines[-1] += " " + w
        else:
            lines.append(w)
    return "".join(f"<span>{e(x)}</span>" for x in lines)


def _hash_witness(r: dict[str, Any]) -> str:
    """The hash prefix with the Telegram witness as a postmark (TC15, TC50)."""
    full = _file_hash(r)
    sent = _alert_time(r)
    prefix = (r.get("alert") or {}).get("prefix") or (full[:16] if full else None)
    if prefix:
        hash_ = f"<span class=\"hash\">{e(prefix)}</span>"
    else:
        hash_ = f"<span class=\"hash none\">{e(PAGE['no_copy'])}</span>"
    if sent and prefix:
        ring = ("<span class=\"ring ring-sent\"><span class=\"vh\">sent to </span><b>Telegram</b>"
                f"<span class=\"vh\"> at </span><span class=\"bridge\">{e(sent[0])}</span>"
                f"<span>{e(sent[1])} UTC</span></span><span class=\"bars\" aria-hidden=\"true\">"
                "</span>")
    elif sent:
        ring = f"<span class=\"ring ring-nocopy\">{_ring_words(PAGE['sent_no_copy'])}</span>"
    else:
        ring = f"<span class=\"ring ring-none\">{_ring_words(PAGE['no_alert'])}</span>"
    return f"<div class=\"hw\">{hash_}{ring}</div>"


def _witness_line(r: dict[str, Any]) -> str:
    sent = _alert_time(r)
    if sent and _file_hash(r):
        utc = f"<span class=\"nw\">{e(sent[0])} {e(sent[1])} UTC</span>"
        head = e(PAGE["sent_to"]).replace("{utc} UTC", utc)
        note = PAGE["witness_sent"]
    elif sent:
        head, note = e(PAGE["sent_no_copy"]) + f" ({e(sent[0])} {e(sent[1])} UTC)", \
            PAGE["witness_sent"]
    else:
        head, note = e(PAGE["no_alert"]), PAGE["witness_none"]
    return f"<p class=\"witness\">{head}<small>{e(note)}</small></p>"


def _items(r: dict[str, Any]) -> list[tuple[str, float]]:
    out = []
    for i in (r.get("cost") or {}).get("items") or []:
        if isinstance(i, dict) and isinstance(i.get("usd"), (int, float)):
            out.append((cost_name(i.get("what")), i["usd"]))
    return out


def _total(r: dict[str, Any]) -> float:
    t = (r.get("cost") or {}).get("total")
    return t if isinstance(t, (int, float)) else 0.0


def _cost_cell(r: dict[str, Any]) -> str:
    items = _items(r)
    inner = ", ".join(f"<span>{e(n)} {usd(v)}</span>" for n, v in items) if items \
        else e(PAGE["no_paid_call"])
    return (f"<div class=\"cost-total\">{e(PAGE['cost_total'].format(total=usd(_total(r))))}</div>"
            f"<div class=\"cost-items\">({inner})</div>")


def _marks(r: dict[str, Any]) -> str:
    v = r.get("verdict")
    badge = (f"<span class=\"verdict {VERDICT_CLASS.get(v, 'v-nochange')}\">{e(v)}</span>" if v
             else f"<span class=\"verdict v-none\">{e(PAGE['no_verdict'])}</span>")
    replay = f" <span class=\"replay\">{e(PAGE['replay'])}</span>" if r.get("replay") else ""
    return badge + replay


def _vlink(rid: str) -> str:
    return "/verify/" + e(rid)


# ---------- / ----------

def home(receipts: list[dict[str, Any]], video_url: str, sample: bool) -> str:
    video = (f"<a class=\"video\" href=\"{e(video_url)}\">{e(PAGE['video'])}</a>" if video_url
             else f"<p class=\"video\">{e(PAGE['video_coming'])}</p>")
    header = (f"<header class=\"head on-blue\"><div class=\"name\">{e(PAGE['name'])}</div>"
              f"<p class=\"sentence\">{e(PAGE['sentence'])}</p>{video}</header>")
    sample = sample or any(r.get("replay") for r in receipts)
    title = (f"<div class=\"title-row\"><h2>{e(PAGE['receipts'])}</h2>{_sample(sample)}</div>")
    if receipts:
        cols = PAGE["columns"]
        head = "".join(f"<th scope=\"col\">{e(c)}</th>" for c in cols[:-1]) + \
            f"<th scope=\"col\"><span class=\"vh\">{e(cols[-1])}</span></th>"
        rows = []
        for r in receipts:
            rid = r.get("id") or ""
            kind = PAGE["kinds"].get(r.get("kind"), r.get("kind"))
            rows.append(
                "<tr>"
                f"<td class=\"c-verdict\"><div class=\"marks\">{_marks(r)}</div><div class=\"rules\">"
                f"{e(PAGE['rules'].format(rules_version=r.get('rules_version')))}</div></td>"
                f"<td class=\"c-watch\"><span class=\"watch\">{e(r.get('watch'))}</span> "
                f"<span class=\"kind\">{e(kind)}</span></td>"
                f"<td class=\"c-time\">{_utc(r.get('stamp'))}</td>"
                f"<td class=\"c-hash\">{_hash_witness(r)}</td>"
                f"<td class=\"c-cost\">{_cost_cell(r)}</td>"
                f"<td class=\"c-link\"><a href=\"{_vlink(rid)}\">{e(PAGE['recheck_link'])}"
                f"<span class=\"vh\"> {e(rid)}</span></a></td>"
                "</tr>")
        table = (f"<table class=\"receipts\">\n<thead><tr>{head}</tr></thead>\n<tbody>\n"
                 + "\n".join(rows) + "\n</tbody>\n</table>")
    else:
        table = f"<p class=\"empty\">{e(PAGE['receipts_empty'])}</p>"
    form = ("<form class=\"recheck\" action=\"/check\" method=\"post\">"
            f"<h2>{e(PAGE['form_title'])}</h2><label for=\"rid\">{e(PAGE['form_label'])}</label>"
            "<div class=\"field\"><input id=\"rid\" name=\"id\" type=\"text\" autocomplete=\"off\" "
            "autocapitalize=\"off\" spellcheck=\"false\" required>"
            f"<button type=\"submit\">{e(PAGE['form_button'])}</button></div>"
            f"<p>{e(PAGE['form_help'])}</p></form>")
    claims = "".join(f"<li><strong>{e(a)}</strong> {e(b)}</li>" if a else f"<li>{e(b)}</li>"
                     for a, b in PAGE["claims"])
    main = (f"<section class=\"titled\">{title}\n{table}\n</section>\n<div class=\"two\">{form}"
            f"<section class=\"titled\"><h2>{e(PAGE['claims_title'])}</h2>"
            f"<ol class=\"claims\">{claims}</ol></section></div>")
    return _doc(PAGE["name"], header, main)


# ---------- errors ----------

def error(code: int) -> str:
    main = (f"<section class=\"small\"><h1>{e(PAGE[f'{code}_title'])}</h1><p>"
            f"{e(PAGE[f'{code}_body'])} <a href=\"/\">{e(PAGE['error_back'])}</a></p></section>")
    return _doc(PAGE[f"{code}_title"], _slim(), main)


# ---------- /verify ----------

def _result(out: dict[str, Any], r: dict[str, Any]) -> str:
    code = out.get("result")
    rv = r.get("rules_version")
    if code == "PASS" and r.get("kind") == "package":
        rules = ", ".join((r.get("package") or {}).get("rules_fired") or []) or "none"
        text = PAGE["PASS_package"].format(rules_version=rv, rules=rules)
    elif code == "PASS":
        text = PAGE["PASS"].format(rules_version=rv, verdict=r.get("verdict"))
    elif code == "MISMATCH":
        text = PAGE["MISMATCH"].format(reason=out.get("reason"))
    elif code == "RULES CHANGED":
        text = PAGE["RULES CHANGED"].format(rules_version=rv, today=out.get("today_rules_version"))
    elif code == "RECORD ONLY" and r.get("copy_filename"):
        text = out.get("reason") or ""  # Q-06-13: a receipt with a copy says why (Q-09b-4)
    else:
        text = PAGE.get(code, out.get("reason") or "")
    today = ""
    if out.get("today_labelled"):
        today = (f"<p class=\"today\"><span class=\"label\">{e(PAGE['today_label'])}</span>"
                 f"{e(PAGE['today'].format(today=out.get('today_rules_version'), verdict=out.get('today_result')))}"
                 "</p>")
    return (f"<section class=\"result {RESULT_CLASS.get(code, 'r-mismatch')}\" aria-label=\""
            f"{e(PAGE['result_label'])}\"><div class=\"code\">{e(code)}</div><p>{e(text)}</p>"
            f"{today}</section>")


def _receipt_box(r: dict[str, Any], sample: bool) -> str:
    if r.get("kind") == "breach":
        rule = PAGE["breach_rule"]
    elif r.get("kind") == "package" and (r.get("package") or {}).get("rules_fired"):
        rule = PAGE["rules_fired_line"].format(rules=", ".join(r["package"]["rules_fired"]))
    else:
        rule = PAGE["rule_line"].format(rule=r.get("rule") or "not stated")
    items = _items(r)
    lines = "".join(f"<div><span>{e(n)}</span><span>USD {usd(v)}</span></div>" for n, v in items) \
        or f"<div><span>{e(PAGE['no_paid_call'])}</span><span>USD {usd(0)}</span></div>"
    total = usd(_total(r))
    summary = ", ".join(f"{n} {usd(v)}" for n, v in items) or PAGE["no_paid_call"]
    return (f"<article class=\"receipt\" aria-label=\"{e(PAGE['receipt_label'])}\">"
            "<div class=\"stripe\"></div><div class=\"in\">"
            f"<div class=\"marks\">{_marks(r)}<span class=\"rule\">{e(rule)}</span></div>"
            f"{_hash_witness(r)}{_witness_line(r)}"
            f"<div class=\"lines\">{lines}<div class=\"total\"><span>{e(PAGE['total'])}</span>"
            f"<span>USD {total}</span></div><span class=\"sum\">USD {total} ({e(summary)})</span></div>"
            f"<div class=\"last\"><span>{e(PAGE['rules'].format(rules_version=r.get('rules_version')))}"
            f"</span><span>{e(r.get('id'))}</span>{_sample(sample)}</div></div></article>")


def _hashes(r: dict[str, Any], copy_sha: str | None) -> str:
    full = _file_hash(r)
    if not full:
        return f"<section class=\"sec\"><h2>{e(PAGE['hashes'])}</h2><p>{e(PAGE['no_copy_hashes'])}</p></section>"
    rows = [(PAGE["file_sha256"], e(full))]
    if copy_sha is not None and copy_sha != full:
        rows.append((PAGE["file_sha256_now"], e(copy_sha)))
    prefix = (r.get("alert") or {}).get("prefix")
    if prefix:
        rows.append((PAGE["prefix_sent"], e(prefix)))
    else:
        rows.append((PAGE["prefix_sent"], f"{e(full[:16])} <small>{e(PAGE['prefix_from_record'])}</small>"))
    ok = copy_sha is not None and copy_sha[:16] == (prefix or full[:16])
    prev = (r.get("previous") or {}).get("body_sha256")
    sha1 = ((r.get("hashes") or {}).get("box_sha1") or {}).get("value")
    out = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in rows)
    out += (f"<div><dd class=\"match{'' if ok else ' no'}\">"
            f"{e(PAGE['prefix_match'] if ok else PAGE['prefix_no_match'])}</dd></div>")
    if prev:
        out += f"<div><dt>{e(PAGE['previous_sha256'])}</dt><dd>{e(prev)}</dd></div>"
    if sha1:
        out += (f"<div><dt>{e(PAGE['box_sha1'])}</dt><dd>{e(sha1)} <small>"
                f"{e(PAGE['box_sha1_note'])}</small></dd></div>")
    return f"<section class=\"sec\"><h2>{e(PAGE['hashes'])}</h2><dl class=\"kv\">{out}</dl></section>"


def _change(r: dict[str, Any]) -> str:
    diff = r.get("diff") or {}
    rows = [f"<div class=\"rem\"><b>{e(PAGE['removed'])}</b><span>{e(x)}</span></div>"
            for x in diff.get("removed") or []]
    rows += [f"<div class=\"add\"><b>{e(PAGE['added'])}</b><span>{e(x)}</span></div>"
             for x in diff.get("added") or []]
    if not rows:
        return ""
    return f"<section class=\"sec\"><h2>{e(PAGE['change'])}</h2><div class=\"diff\">{''.join(rows)}</div></section>"


def _package(r: dict[str, Any]) -> str:
    p = r.get("package") or {}
    if r.get("kind") != "package" or not p:
        return ""
    rows = [(PAGE["suspect_release"], f"{p.get('name')} {p.get('bad')}" if p.get("bad") else None),
            (PAGE["last_good"], p.get("good")), (PAGE["your_repo"], p.get("exposure"))]
    out = "".join(f"<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>" for k, v in rows if v)
    return f"<section class=\"sec\"><h2>{e(PAGE['suspect_release'])}</h2><dl class=\"kv\">{out}</dl></section>" \
        if out else ""


def _key_scan(r: dict[str, Any]) -> str:
    ks = r.get("key_scan")
    if not isinstance(ks, dict):
        return ""
    counts = ks.get("counts") or {}
    logins = sum(v for k, v in counts.items() if str(k).startswith("login:") and isinstance(v, int))
    patterns = ks.get("patterns") or []
    result = PAGE["key_scan_clean"] if not ks.get("found") else \
        "key patterns found: " + ", ".join(str(p) for p in patterns)
    return (f"<p class=\"mono\">{e(PAGE['key_scan'].format(result=result, patterns=len(patterns), logins=logins))}"
            "</p>")


def _refusals(r: dict[str, Any]) -> str:
    names = PAGE["refusal_fields"]
    rows = "".join(
        "<div class=\"refusal\">" + " ".join(
            f"<b>{e(n)}</b> {e(x.get(k))}" for n, k in zip(names, ("call", "layer", "status", "body")))
        + "</div>" for x in r.get("refusals") or [] if isinstance(x, dict))
    body = rows or f"<p>{e(PAGE['no_refusals'])}</p>"
    flags = r.get("injection_flags") or []
    if flags:
        body += (f"<h2>{e(PAGE['injection_flags'])}</h2>"
                 + "".join(f"<div class=\"refusal\">{e(f)}</div>" for f in flags)
                 + f"<p class=\"note\">{e(PAGE['injection_note'])}</p>")
    return f"<section class=\"sec\"><h2>{e(PAGE['refusals'])}</h2>{body}{_key_scan(r)}</section>"


def _downloads(r: dict[str, Any], record_only: bool, public_url: str) -> str:
    base = _vlink(r.get("id") or "")
    links = []
    if r.get("copy_filename"):
        links.append(f"<a href=\"{base}/copy\">{e(PAGE['download_copy'])}</a>")
    if r.get("previous"):
        links.append(f"<a href=\"{base}/previous\">{e(PAGE['download_previous'])}</a>")
    links.append(f"<a href=\"{base}/receipt.json\">{e(PAGE['download_receipt'])}</a>")
    cmd = PAGE["laptop_cmd"]
    if record_only:  # Q-06-13: --files needs a copy; --from reads this page's downloads
        cmd = PAGE["laptop_cmd_from"]
        if public_url:
            cmd = cmd.replace("<url>", f"{public_url}/verify/{r.get('id')}")
    return (f"<section class=\"sec\" id=\"downloads\"><h2>{e(PAGE['downloads'])}</h2>"
            f"<div class=\"downloads\">{''.join(links)}</div><h2>{e(PAGE['laptop'])}</h2>"
            f"<pre class=\"cmd\"><code>{e(cmd)}</code></pre></section>")


def verify(r: dict[str, Any], out: dict[str, Any], copy_sha: str | None, sample: bool,
           public_url: str = "") -> str:
    sample = sample or bool(r.get("replay"))
    top = (f"<div class=\"vtop\"><a class=\"back\" href=\"/\">{e(PAGE['back'])}</a>"
           f"<h1 class=\"rid\">{e(r.get('id'))}</h1><div class=\"first\">{_result(out, r)}"
           f"{_receipt_box(r, sample)}</div></div>")
    cols = (f"<div class=\"cols\">{_hashes(r, copy_sha)}{_change(r)}{_package(r)}{_refusals(r)}"
            f"{_downloads(r, out.get('result') == 'RECORD ONLY', public_url)}</div>")
    return _doc(f"{PAGE['name']} {r.get('id')}", _slim(), top + "\n" + cols)
