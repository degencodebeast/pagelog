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
])
def test_bad_url_or_receipt_stops_before_any_get(gate, monkeypatch, url, rid):
    monkeypatch.setenv("PAGELOG_PUBLIC_URL", url)
    monkeypatch.setenv("PAGELOG_LIVE_RECEIPT", rid)
    assert V.live(args()) == 2 and gate == []
