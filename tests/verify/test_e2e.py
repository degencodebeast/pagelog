"""The real watch loop writes a copy and a receipt; the real `pagelog verify` re-checks them."""
import json
from pathlib import Path

import httpx
import pytest

from pagelog import cli
from pagelog.core import config, gateway, interfaces, store
from pagelog.watch import scoring

FIX = Path(__file__).parent.parent / "fixtures"
PAGE_A = "# Plans\nPrice: $20 per month\n"
PAGE_B = "# Plans\nPrice: $30 per month\n"


@pytest.fixture
def loop(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    monkeypatch.setattr(scoring, "score", lambda c: {
        "score": 2, "reason": "fake", "requested_model": "m", "model": "m", "provider": "p",
        "usage": None, "cost_usd": 0.0, "error": None, "refusal": None})
    monkeypatch.setattr(interfaces, "alert_send", lambda r: {"message_id": 7, "date": 1795000000})
    config.set_value("chat_id", "TEST-CHAT")
    config.set_value("watch.demo.slug", "demo")
    config.set_value("watch.demo.url", "https://example.test/p")

    page = {"body": ""}

    def handle(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json=json.loads((FIX / "05a" / "gateway_list.json").read_text()))
        if req.method == "POST":
            return httpx.Response(200, json=json.loads((FIX / "07" / "apify_run_ok.json").read_text()))
        return httpx.Response(200, json=[{"markdown": page["body"],
                                          "fetch": {"httpStatusCode": 200, "loadedUrl": "https://example.test/p"}}])

    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handle))

    def run(first: str, second: str):
        from pagelog import watch
        for i, body in enumerate((first, second)):
            monkeypatch.setenv("PAGELOG_NOW", f"2026-11-27T0{8 + i}:00:00+00:00")
            page["body"] = body
            receipts = watch.check("demo")
        rcpt = receipts[0]
        copy = store.read_cache("demo", rcpt["copy_filename"])
        prev = store.read_cache("demo", rcpt["previous"]["box_path"].rsplit("/", 1)[-1])
        paths = []
        for name, data in (("copy", copy), ("prev", prev), ("receipt", json.dumps(rcpt).encode())):
            (tmp_path / name).write_bytes(data)
            paths.append(str(tmp_path / name))
        return rcpt, paths
    return run


def test_real_loop_then_cli_verify_pass_then_mismatch(loop, capsys):
    rcpt, paths = loop(PAGE_A, PAGE_B)
    assert rcpt["verdict"] == "ALERT"
    assert cli.main(["verify", "--files", *paths]) == 0
    assert capsys.readouterr().out.startswith("PASS")
    data = bytearray(open(paths[0], "rb").read())
    data[-2] ^= 1
    open(paths[0], "wb").write(bytes(data))
    assert cli.main(["verify", "--files", *paths]) == 1
    assert capsys.readouterr().out.startswith("MISMATCH")


def test_sectioned_watch_end_to_end(loop, monkeypatch, capsys):
    config.set_value("watch.demo.section_start", "## Plans")
    rcpt, paths = loop("Banner: ends Friday\n## Plans\nPrice: $20 per month\n",
                       "Banner: ends Monday\n## Plans\nPrice: $30 per month\n")
    assert "section_start" in open(paths[0]).read()
    assert cli.main(["verify", "--files", *paths]) == 0
    assert capsys.readouterr().out.startswith("PASS")
