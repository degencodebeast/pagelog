"""Ticket 15, offline part: the page loop from a page edit to the phone and the browser."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from pagelog import cli
from pagelog.core import config, store
from pagelog.design.text import PAGE
from pagelog.verify import from_url

FILL = "Every plan includes email support, a shared inbox, usage reports and a monthly invoice. " * 3
PAGE_A = f"# Plans\nPrice: $20 per month\n{FILL}\n"
CHAT = "CHAT-ID-77001"  # the chat id the conftest writes into the config
CRON = {"X-Pagelog-Cron": "cron-secret-for-tests"}
FIX = Path(__file__).parent / "fixtures"  # not imported from conftest: other conftests share the name
PRICE_EDIT = PAGE_A.replace("$20", "$30")
COSMETIC = PAGE_A.replace("Price:", "**Price:**").replace("# Plans\n", "# Plans\n\n\n")
REWORD = PAGE_A.replace("shared inbox", "team inbox")


def _to_the_chat(world):
    assert world.telegram and {p["chat_id"] for p in world.telegram} == {CHAT}


def _first_copy(world):
    world.at("2026-11-27T08:00:00+00:00")
    (r,) = world.check()
    assert r["verdict"] == "FIRST COPY"
    return r


def _alert(world):
    _first_copy(world)
    world.at("2026-11-27T09:00:00+00:00")
    world.page(PRICE_EDIT)
    (r,) = world.check()
    return r


def test_price_edit_gives_one_alert_with_cost_on_the_phone(world):
    r = _alert(world)
    assert r["verdict"] == "ALERT" and r["kind"] == "page"
    (text,) = world.messages()
    _to_the_chat(world)
    assert "ALERT" in text and "demo" in text
    assert "$20" in text and "$30" in text
    assert "Cost: USD 0.0001. Apify 0.00005 for 1 read, OpenRouter score 0.00005." in text
    assert r["alert"]["message_id"] == 101 and r["cost"]["total"] > 0


def test_cosmetic_edit_is_silent(world):
    _first_copy(world)
    world.at("2026-11-27T09:00:00+00:00")
    world.page(COSMETIC)
    (r,) = world.check()
    assert r["verdict"] == "NO CHANGE"
    assert world.messages() == [] and world.score_calls == []


def test_js_page_is_read_after_the_script_ran(world):
    """The plain fetch shows `$-`; the rendered fetch shows `$0.40`. The watch asks for the
    render, keeps the region note and the receipt says both."""
    static = (FIX / "js_page_static.synthetic.md").read_text()
    rendered = (FIX / "js_page_rendered.synthetic.md").read_text()
    world.apify_bodies.update(static=static, rendered=rendered)
    config.set_value("watch.js.slug", "js")
    config.set_value("watch.js.url", "https://example.test/js")
    config.set_value("watch.js.render_wait_ms", "3000")
    config.set_value("watch.js.region_note", "price table: West Europe")
    (plain,) = world.check("demo")        # no render: the page as the plain fetch sees it
    assert "$-" in store.read_cache("demo", plain["copy_filename"]).decode()
    (r,) = world.check("js")
    assert world.apify_payloads[-1]["wait"] == 3000
    copy = store.read_cache("js", r["copy_filename"]).decode()
    assert "$0.40" in copy and "$-" not in copy
    assert r["region_note"] == "price table: West Europe" and r["render"] == {"wait_ms": 3000}
    world.at("2026-11-27T09:00:00+00:00")
    world.apify_bodies["rendered"] = rendered.replace("$0.40", "$0.50")
    (r2,) = world.check("js")
    assert r2["verdict"] == "ALERT" and "$0.40" in world.messages()[-1]


def test_daily_summary_lists_the_review(world):
    from pagelog import alert
    _first_copy(world)
    world.at("2026-11-27T09:00:00+00:00")
    world.page(REWORD)
    world.score = 1
    (r,) = world.check()
    assert r["verdict"] == "REVIEW" and world.messages() == []   # REVIEW waits for the summary
    alert.daily_summary("2026-11-27")
    (text,) = world.messages()
    _to_the_chat(world)
    assert "Daily summary for 2026-11-27" in text and "1 REVIEW" in text
    assert "demo" in text and r["id"] in text


def test_cron_runs_the_check_and_writes_slot_records(world, client, cron_runs_check):
    _first_copy(world)
    world.page(PRICE_EDIT)
    world.at("2026-11-27T10:00:30+00:00")
    assert client.post("/cron", headers=CRON).status_code == 202
    assert cron_runs_check["exit"] == [0] and len(cron_runs_check["holds"]) == 1
    slots = [(x["job"], x["status"]) for x in world.ledger() if x["event"] == "slot"]
    assert slots == [("check", "started"), ("check", "done")]
    (text,) = world.messages()
    _to_the_chat(world)
    assert "ALERT" in text
    world.at("2026-11-27T10:02:00+00:00")                  # inside the 5 minute gap
    assert client.post("/cron", headers=CRON).status_code == 429
    assert ("check", "doubled") in [(x["job"], x["status"]) for x in world.ledger()
                                    if x["event"] == "slot"]
    assert len(world.messages()) == 1                      # the refused call sent nothing


def test_lowered_cap_stops_the_check_with_the_budget_message(world):
    _first_copy(world)
    config.set_value("day_cap_usd", "0.001")
    world.at("2026-11-27T09:00:00+00:00")
    world.page(PRICE_EDIT)
    calls = len(world.apify_payloads)
    assert world.check() == []
    assert len(world.apify_payloads) == calls and world.messages() == []
    (skip,) = [e for e in world.ledger() if e["event"] == "check_skipped"]
    assert skip["what"] == "budget exhausted, resumes on 2026-11-28"


def test_home_shows_the_video_line_the_check_form_and_the_receipt(world, client):
    r = _alert(world)
    html = client.get("/").text
    assert PAGE["video_coming"] in html
    config.set_value("video_url", "https://video.example/pagelog")
    world.at("2026-11-27T09:02:00+00:00")                  # past the 60 s page cache
    html = client.get("/").text
    assert f'<a class="video" href="https://video.example/pagelog">{PAGE["video"]}</a>' in html
    assert '<form class="recheck" action="/check" method="post">' in html
    assert f'href="/verify/{r["id"]}"' in html and ">ALERT<" in html
    assert "<script" not in html.lower()


def test_verify_passes_for_the_receipt_the_phone_got(world, client):
    r = _alert(world)
    html = client.get(f"/verify/{r['id']}").text
    assert '<div class="code">PASS</div>' in html
    assert r["alert"]["prefix"] in html and r["alert"]["prefix"] in world.messages()[0]


class _Bridge(BaseHTTPRequestHandler):
    client = None

    def do_GET(self):
        r = self.client.get(self.path)
        self.send_response(r.status_code)
        self.send_header("Content-Length", str(len(r.content)))
        self.end_headers()
        self.wfile.write(r.content)

    def log_message(self, *a):
        pass


@pytest.fixture
def local_server(client):
    _Bridge.client = client
    srv = HTTPServer(("127.0.0.1", 0), _Bridge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def test_pagelog_verify_from_a_local_server_passes(world, local_server, capsys):
    r = _alert(world)
    url = f"{local_server}/verify/{r['id']}"
    assert from_url(url)["result"] == "PASS"
    assert cli.main(["verify", "--from", url]) == 0
    assert "PASS" in capsys.readouterr().out
