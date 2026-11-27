"""S12 and S9 pages: `/`, `/verify`, downloads, styles and fonts, `/demo/pricing`."""
import hashlib
from html import escape
import re
from urllib.parse import urljoin

from pagelog.core import config, receipt, store
from pagelog.design.text import PAGE
from pagelog.verify import from_url_with

CHAT = "CHAT-ID-77001"  # the chat id the conftest writes into the config


def _unknown():
    return receipt.new("unknown", "docs-limits", stamp="20261127T020014Z", verdict="UNKNOWN",
                       rule="fetch gave 302", cost={"items": [{"what": "apify fetch", "usd": 0.002}],
                                                    "total": 0.002},
                       alert={"message_id": 9, "date": 1795000000, "prefix": None,
                              "prefix_of": None})


def _breach():
    return receipt.new("breach", "breach", stamp="20261127T094530Z",
                       refusals=[{"call": "DELETE /2.0/files/1", "layer": "our_block_list",
                                  "status": 403, "body": "endpoint is blocked by policy"}])


def test_home_lists_receipts_with_no_script_and_no_chat_id(client, loop, no_paid, put):
    put(_unknown())
    html = client.get("/").text
    assert "<script" not in html.lower()
    assert CHAT not in html
    assert PAGE["sentence"] in html and PAGE["claims_title"] in html
    assert f'href="/verify/{loop["id"]}"' in html
    assert loop["alert"]["prefix"] in html and ">ALERT<" in html
    assert 'href="/verify/docs-limits/20261127T020014Z"' in html
    assert PAGE["sent_no_copy"].split()[0] in html  # TC50: UNKNOWN alert, no copy to witness
    assert '<form class="recheck" action="/check" method="post">' in html
    assert PAGE["sample"] not in html  # real receipts carry no sample label


def test_empty_video_url_shows_video_coming(client):
    html = client.get("/").text
    assert f'<p class="video">{PAGE["video_coming"]}</p>' in html and 'class="video" href' not in html


def test_video_url_is_a_link(client, monkeypatch):
    config.set_value("video_url", "https://video.example/pagelog")
    html = client.get("/").text
    assert f'<a class="video" href="https://video.example/pagelog">{PAGE["video"]}</a>' in html
    assert PAGE["video_coming"] not in html


def test_sample_data_label_when_the_store_holds_sample_data(client, monkeypatch, put):
    monkeypatch.setenv("PAGELOG_SAMPLE_DATA", "1")
    r = put(_breach())
    assert PAGE["sample"] in client.get("/").text
    assert PAGE["sample"] in client.get(f"/verify/{r['id']}").text


def test_replay_receipt_shows_the_sample_label(client, put):
    put({**_breach(), "replay": True})
    html = client.get("/").text
    assert PAGE["sample"] in html and f'>{PAGE["replay"]}<' in html


def test_home_is_cached_for_60_seconds_by_the_clock(client, monkeypatch, put):
    first = client.get("/").text
    assert PAGE["receipts_empty"] in first
    put(_breach())
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:01:29+00:00")  # 59 s later
    assert client.get("/").text == first
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:01:31+00:00")  # 61 s later
    assert "breach/20261127T094530Z" in client.get("/").text


def test_home_reads_the_store_once_inside_the_cache(client, monkeypatch):
    from pagelog.core import interfaces
    calls = []
    real = interfaces.store_list_receipts
    monkeypatch.setattr(interfaces, "store_list_receipts", lambda n: calls.append(n) or real(n))
    for _ in range(5):
        assert client.get("/").status_code == 200
    assert calls == [20]


def test_verify_pass_on_a_real_loop_receipt_with_no_paid_call(client, loop, no_paid):
    html = client.get(f"/verify/{loop['id']}").text
    assert '<div class="code">PASS</div>' in html
    assert "<script" not in html.lower() and CHAT not in html
    assert loop["hashes"]["file_sha256"]["value"] in html
    assert PAGE["prefix_match"] in html
    for part in ("copy", "previous", "receipt.json"):
        assert f'href="/verify/{loop["id"]}/{part}"' in html


def test_downloads_are_the_stored_bytes(client, loop):
    watch = loop["watch"]
    copy = client.get(f"/verify/{loop['id']}/copy")
    assert copy.headers["x-content-type-options"] == "nosniff"
    assert copy.content == store.read_cache(watch, loop["copy_filename"])
    assert hashlib.sha256(copy.content).hexdigest() == loop["hashes"]["file_sha256"]["value"]
    prev = client.get(f"/verify/{loop['id']}/previous").content
    assert prev == store.read_cache(watch, loop["previous"]["box_path"].rsplit("/", 1)[-1])
    raw = client.get(f"/verify/{loop['id']}/receipt.json").content
    assert raw == store.read_cache(watch, f"{loop['stamp']}.json")


def test_pagelog_verify_from_the_service_urls_passes(client, loop):
    """Q-09-1: `verify --from` reads `<url>/receipt.json`, `/copy` and `/previous`."""
    def fetch(url):
        r = client.get(url)
        assert r.status_code == 200, url
        return r.content
    out = from_url_with(f"http://testserver/verify/{loop['id']}", fetch)
    assert out["result"] == "PASS"


def test_verify_edited_copy_is_mismatch(client, loop):
    path = store.cache_dir("demo") / loop["copy_filename"]
    data = bytearray(path.read_bytes())
    data[-2] ^= 1
    path.write_bytes(bytes(data))
    html = client.get(f"/verify/{loop['id']}").text
    assert '<div class="code">MISMATCH</div>' in html and PAGE["prefix_no_match"] in html


def test_verify_unknown_receipt_shows_the_witness_and_record_only(client, no_paid, put):
    r = put(_unknown())
    html = client.get(f"/verify/{r['id']}").text
    assert '<div class="code">RECORD ONLY</div>' in html
    assert "2026-11-18" in html  # Telegram's server date 1795000000, the outside witness
    assert escape(PAGE["no_copy_hashes"]) in html
    assert f'href="/verify/{r["id"]}/copy"' not in html


def test_verify_breach_lists_refusals(client, put):
    r = put(_breach())
    html = client.get(f"/verify/{r['id']}").text
    assert "our_block_list" in html and PAGE["breach_rule"] in html


def test_verify_bad_id_400_and_unknown_id_404(client):
    assert client.get("/verify/../../etc/passwd").status_code in (400, 404)
    r = client.get("/verify/not-an-id")
    assert r.status_code == 400 and PAGE["400_title"] in r.text
    r = client.get("/verify/demo/20261127T000000Z")
    assert r.status_code == 404 and PAGE["404_title"] in r.text
    assert client.get("/verify/demo/20261127T000000Z/copy").status_code == 404


def test_receipt_text_is_escaped(client, put):
    put(receipt.new("breach", "breach", stamp="20261127T094530Z",
                            refusals=[{"call": "<script>x</script>", "layer": "dns",
                                       "status": None, "body": "<b>"}]))
    html = client.get("/verify/breach/20261127T094530Z").text
    assert "<script" not in html and "&lt;script&gt;" in html


def test_css_and_its_seven_fonts_load_from_the_app(client):
    """Q-06-12: each font url() resolves against the CSS URL and is served as font/woff2."""
    page = client.get("/").text
    href = re.search(r'<link rel="stylesheet" href="([^"]+)">', page).group(1)
    css = client.get(href)
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    urls = re.findall(r"url\(([^)]+)\)", css.text)
    assert len(urls) == 7
    for u in urls:
        r = client.get(urljoin(f"http://testserver{href}", u.strip("'\"")))
        assert r.status_code == 200, u
        assert r.headers["content-type"] == "font/woff2"


def test_demo_pricing_is_served_from_the_data_folder(client, home):
    assert client.get("/demo/pricing").status_code == 404
    (home / "demo_pricing.html").write_text("<h1>Plans</h1><p>$20 per month</p>")
    r = client.get("/demo/pricing")
    assert r.status_code == 200 and "$20 per month" in r.text
    assert r.headers["content-type"].startswith("text/html")


def test_record_only_with_no_copy_shows_the_fixed_sentence_and_the_from_command(client, put):
    config.set_value("public_url", "https://pagelog.example")
    r = put(_breach())
    html = client.get(f"/verify/{r['id']}").text
    assert '<div class="code">RECORD ONLY</div>' in html
    assert escape(PAGE["RECORD ONLY"]) in html
    assert f"pagelog verify --from https://pagelog.example/verify/{r['id']}" in html
    assert escape(PAGE["laptop_cmd"]) not in html


def test_record_only_without_public_url_keeps_the_url_placeholder(client, put):
    r = put(_breach())
    assert escape(PAGE["laptop_cmd_from"]) in client.get(f"/verify/{r['id']}").text


def test_package_record_only_shows_its_reason(client, put, monkeypatch):
    """Q-09b-4: a package receipt with a copy but no last_seen is RECORD ONLY with a reason."""
    from pagelog.core import interfaces
    monkeypatch.setattr(interfaces, "release_suspect", lambda record, tags, last=None: [])
    copy = b'{"name": "demo-pkg"}'
    d = store.cache_dir("demo-pkg")
    d.mkdir(parents=True, exist_ok=True)
    (d / "20261127T090000Z.copy.json").write_bytes(copy)
    sha = hashlib.sha256(copy).hexdigest()
    r = put(receipt.new(
        "package", "demo-pkg", stamp="20261127T090000Z", verdict="NO CHANGE",
        copy_filename="20261127T090000Z.copy.json",
        hashes={"file_sha256": {"algo": "sha256", "of": "file", "value": sha}},
        package={"name": "demo-pkg", "good": None, "bad": None, "rules_fired": []}))
    html = client.get(f"/verify/{r['id']}").text
    assert '<div class="code">RECORD ONLY</div>' in html
    assert "copy hash and suspect rules match; verdict and good pin not checked" in html
    assert escape(PAGE["RECORD ONLY"]) not in html
    assert "pagelog verify --from" in html
