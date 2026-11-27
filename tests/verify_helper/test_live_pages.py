"""The verify helper's live pages scene, driven offline: its GET goes to the real Starlette app
through TestClient (the service test fixtures: the real watch loop on fake transports). No
network, no paid call, nothing leaves this process."""
import importlib.util
from pathlib import Path
from urllib.parse import urlsplit

import pytest

TESTS = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "verify_helper_pages", TESTS.parent / ".claude/skills/verify/verify.py")
V = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V)

_SC = importlib.util.spec_from_file_location("service_fixtures", TESTS / "service" / "conftest.py")
SC = importlib.util.module_from_spec(_SC)
_SC.loader.exec_module(SC)
_jobs_inline, home, no_paid, client, loop = SC._jobs_inline, SC.home, SC.no_paid, SC.client, SC.loop

BASE = "https://pagelog.test"


@pytest.fixture
def gate(monkeypatch, tmp_path, client):
    """Open the gate and point the helper's one GET at the app. Every URL must be the base."""
    urls = []

    def get(url):
        assert url.startswith(BASE + "/")
        urls.append(url)
        r = client.get(urlsplit(url).path)
        return r.status_code, r.text

    monkeypatch.setattr(V, "http_get", get)
    monkeypatch.setenv("PAGELOG_LIVE", "1")
    monkeypatch.setenv("PAGELOG_PUBLIC_URL", BASE)
    monkeypatch.setenv("PAGELOG_EVIDENCE", str(tmp_path / "ev"))
    return urls


def args(name="pages", live=True):
    return type("A", (), {"name": name, "live": live, "evidence": None})()


def test_pass_on_200_and_the_pass_word(gate, loop, no_paid, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", loop["id"])
    assert V.live(args()) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith(f"PASS pages (live): {loop['id']}")
    assert gate == [BASE + "/", f"{BASE}/verify/{loop['id']}"]  # two GETs, nothing else
    ev = tmp_path / "ev"
    assert (ev / "pages-live-log.txt").read_text().endswith(f"PASS pages (live): {loop['id']}\n")
    assert V.PASS_WORD in (ev / "pages-live-verify.html").read_text()
    assert (ev / "pages-live-home.html").exists()


def test_pass_word_on_a_non_200_still_fails(gate, loop, no_paid, monkeypatch, capsys):
    """The real PASS page, but the edge answers 503 (for example a proxy error that echoes it)."""
    real = V.http_get
    monkeypatch.setattr(V, "http_get", lambda url: (503, real(url)[1]))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", loop["id"])
    assert V.live(args()) == 1
    out = capsys.readouterr().out
    assert "shows the PASS word: found" in out
    assert out.rstrip().endswith("FAIL pages (live): GET / is 200")


def test_pass_page_with_a_503_on_verify_only_fails(gate, loop, no_paid, monkeypatch, capsys):
    """Home answers 200; /verify sends the real PASS page but with status 503."""
    real = V.http_get
    monkeypatch.setattr(V, "http_get", lambda url: (
        lambda s, b: (503 if "/verify/" in url else s, b))(*real(url)))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", loop["id"])
    assert V.live(args()) == 1
    out = capsys.readouterr().out
    assert "GET / -> 200" in out and f"GET /verify/{loop['id']} -> 503" in out
    assert "shows the PASS word: found" in out
    assert out.rstrip().endswith(f"FAIL pages (live): GET /verify/{loop['id']} is 200")


def test_unknown_receipt_is_404_and_fails(gate, home, no_paid, monkeypatch, capsys):
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", "demo/20261127T080000Z")
    assert V.live(args()) == 1
    out = capsys.readouterr().out
    assert "GET /verify/demo/20261127T080000Z -> 404" in out
    assert out.rstrip().endswith("FAIL pages (live): GET /verify/demo/20261127T080000Z is 200")


def test_200_without_the_pass_word_fails(gate, home, no_paid, put, monkeypatch, capsys):
    from pagelog.core import receipt
    r = put(receipt.new("unknown", "docs-limits", stamp="20261127T020014Z", verdict="UNKNOWN",
                        rule="fetch gave 302", cost={"items": [], "total": 0.0}))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", r["id"])
    assert V.live(args()) == 1
    assert capsys.readouterr().out.rstrip().endswith(
        f"FAIL pages (live): GET /verify/{r['id']} shows the PASS word")


@pytest.fixture(name="put")
def _put():
    return SC.put_receipt


def test_gate_closed_refuses_before_any_get(gate, monkeypatch, capsys):
    monkeypatch.delenv("PAGELOG_LIVE")
    assert V.live(args()) == 3
    assert V.live(args(live=False)) == 3
    assert gate == [] and "REFUSED" in capsys.readouterr().out


@pytest.mark.parametrize("url,rid", [
    ("http://pagelog.test", "demo/20261127T080000Z"),
    ("https://pagelog.test/", "demo/20261127T080000Z"),
    ("https://pagelog.test", "demo/../x"),
    ("https://pagelog.test", ""),
    ("https://u:p@pagelog.test", "demo/20261127T080000Z"),
    ("https://pagelog.test?q=1", "demo/20261127T080000Z"),
    ("https://pagelog.test#x", "demo/20261127T080000Z"),
    ("https://evil.example\\@pagelog.test", "demo/20261127T080000Z"),
    ("https://pagelog.test/x", "demo/20261127T080000Z"),
    ("https://pagelog.test", "../demo/20261127T080000Z"),
    ("https://pagelog.test", "demo/20261127T080000Z/../x"),
])
def test_bad_url_or_receipt_stops_before_any_get(gate, monkeypatch, url, rid):
    monkeypatch.setenv("PAGELOG_PUBLIC_URL", url)
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", rid)
    assert V.live(args()) == 2 and gate == []


def test_bare_pass_outside_the_result_box_fails(gate, loop, no_paid, monkeypatch, capsys):
    """A MISMATCH page from the real app (one byte of the saved copy changed) that also holds
    the bare word PASS in its text."""
    from pagelog.core import store
    copy = Path(store.cache_dir(loop["watch"])) / loop["copy_filename"]
    copy.write_bytes(copy.read_bytes() + b"x")
    real = V.http_get
    monkeypatch.setattr(V, "http_get", lambda url: (lambda s, b: (s, b + "<p>PASS</p>"))(*real(url)))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", loop["id"])
    assert V.live(args()) == 1
    out = capsys.readouterr().out
    assert out.rstrip().endswith(f"FAIL pages (live): GET /verify/{loop['id']} shows the PASS word")
    html = (Path(V.os.environ["PAGELOG_EVIDENCE"]) / "pages-live-verify.html").read_text()
    assert '<div class="code">MISMATCH</div>' in html and "PASS" in html


def test_saved_pages_are_masked(gate, monkeypatch):
    leak = '{"chat_id": 12345} https://api.sprites.dev/v1/gateway/box/AbC_123-x/2.0/folders'
    monkeypatch.setattr(V, "http_get", lambda url: (200, leak + V.PASS_WORD))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", "demo/20261127T080000Z")
    assert V.live(args()) == 0
    ev = Path(V.os.environ["PAGELOG_EVIDENCE"])
    for name in ("home", "verify"):
        text = (ev / f"pages-live-{name}.html").read_text()
        assert "12345" not in text and "AbC_123-x" not in text
        assert '"chat_id": "<masked>"' in text and "/v1/gateway/box/<masked>/" in text


def test_a_redirect_fails_and_is_not_followed(gate, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(V, "http_get", lambda url: calls.append(url) or (302, ""))
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", "demo/20261127T080000Z")
    assert V.live(args()) == 1
    assert calls == [BASE + "/"]  # stops at the first answer: no /verify GET
    assert capsys.readouterr().out.rstrip().endswith("FAIL pages (live): redirect 302")


def test_http_get_does_not_follow_a_302_to_another_host():
    """Two loopback servers: the first answers 302 to the second. The second is never read."""
    import http.server
    import threading

    hits = {"first": 0, "second": 0}

    def handler(name, status, location=None):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits[name] += 1
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.end_headers()
                self.wfile.write(f"{name} host body".encode())

            def log_message(self, *a):
                pass
        return H

    second = http.server.HTTPServer(("127.0.0.1", 0), handler("second", 200))
    first = http.server.HTTPServer(("127.0.0.1", 0), handler(
        "first", 302, f"http://127.0.0.1:{second.server_port}/"))
    for srv in (first, second):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        status, body = V.http_get(f"http://127.0.0.1:{first.server_port}/")
    finally:
        for srv in (first, second):
            srv.shutdown()
            srv.server_close()
    assert (status, hits) == (302, {"first": 1, "second": 0})
    assert body == "first host body"  # the 302 body of the first server
