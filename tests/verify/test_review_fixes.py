import copy as C
import http.server
import json
import threading

import pytest

from pagelog.verify import main, recheck
import sys
from pagelog.verify.recheck import _get, from_url_with
from tests.verify.conftest import NEW, OLD, make_copy, make_receipt, sha


def files(tmp_path, copy, prev, r):
    out = []
    for n, d in (("c", copy), ("p", prev), ("r", json.dumps(r).encode())):
        (tmp_path / n).write_bytes(d)
        out.append(str(tmp_path / n))
    return out


class Server:
    def __init__(self, handler):
        self.s = http.server.HTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.s.server_address[1]}"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def close(self):
        self.s.shutdown()


def test_s1_redirect_is_refused_and_not_followed():
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/other")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = Server(H)
    try:
        with pytest.raises(OSError):
            _get(srv.url + "/verify/x/1/receipt.json")
    finally:
        srv.close()
    assert hits == ["/verify/x/1/receipt.json"]


def test_s1_only_http_and_https():
    with pytest.raises(ValueError, match="only http"):
        _get("file:///etc/hosts")


def test_s1_download_cap(monkeypatch):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"x" * 100)

        def log_message(self, *a):
            pass
    srv = Server(H)
    monkeypatch.setattr(sys.modules["pagelog.verify.recheck"], "MAX_DOWNLOAD", 50)
    try:
        with pytest.raises(ValueError, match="larger than"):
            _get(srv.url + "/a")
    finally:
        srv.close()


def test_s2_malformed_receipt_stops_with_exit_2(tmp_path, capsys):
    prev, cp = make_copy(OLD), make_copy(NEW)
    r = make_receipt(cp, prev)
    r["score"] = {"reason": "x"}
    assert main(["--files", *files(tmp_path, cp, prev, r)]) == 2
    assert capsys.readouterr().err.startswith("stop:")
    r = make_receipt(cp, prev)
    r["previous"] = "p"
    assert main(["--files", *files(tmp_path, cp, prev, r)]) == 2
    assert capsys.readouterr().err.startswith("stop:")


def test_s2_missing_file_stops_with_exit_2(tmp_path, capsys):
    assert main(["--files", str(tmp_path / "a"), str(tmp_path / "b"), str(tmp_path / "c")]) == 2
    assert capsys.readouterr().err.startswith("stop:")


def test_s3_s4_output_labels_receipt_data_and_names_the_receipt(tmp_path, capsys):
    prev, cp = make_copy(OLD), make_copy(NEW)
    r = make_receipt(cp, prev)
    assert main(["--files", *files(tmp_path, cp, prev, r)]) == 0
    out = capsys.readouterr().out
    assert "receipt: demo/20261127T050000Z (20261127T050000Z)" in out
    assert (f"recorded in the receipt: alert prefix {sha(cp)[:16]}, Telegram message 7 at "
            "2026-11-18 11:06:40 UTC") in out
    assert "compare with the message on the phone" in out
    assert "witness" not in out.lower()
    r["alert"] = None
    assert main(["--files", *files(tmp_path, cp, prev, r)]) == 0
    assert "no alert recorded: the copy is checked only against the receipt" in capsys.readouterr().out


def test_s4_from_url_id_must_match_the_receipt(trio):
    copy, prev, r = trio
    got = {"/receipt.json": json.dumps(r).encode(), "/copy": copy, "/previous": prev}
    fetch = lambda u: got["/" + u.rsplit("/", 1)[1]]  # noqa: E731
    out = from_url_with("https://x.test/verify/demo/20261127T999999Z", fetch)
    assert out["result"] == "MISMATCH"
    assert "demo/20261127T050000Z does not match the URL demo/20261127T999999Z" in out["reason"]
    with pytest.raises(ValueError, match="/verify/"):
        from_url_with("https://x.test/other", fetch)


def test_n1_pass_under_other_rules_says_so(trio):
    copy, prev, r = trio
    r["rules_version"] = "pagelog-rules-0.0-ancient"
    out = recheck(copy, prev, r, rules_version="pagelog-rules-0.1-dev")
    assert out["result"] == "PASS"
    assert "replayed with rules pagelog-rules-0.1-dev, recorded pagelog-rules-0.0-ancient" in out["reason"]


def test_n2_mismatch_names_the_field(trio):
    copy, prev, r = trio
    r["verdict"] = "IGNORED"
    out = recheck(copy, prev, r)
    assert out["result"] == "MISMATCH" and "differs in verdict" in out["reason"]


def test_n3_unknown_kind_stops(trio, tmp_path, capsys):
    copy, prev, r = trio
    r["kind"] = "pagelog-receipt"
    with pytest.raises(ValueError, match="unknown receipt kind"):
        recheck(copy, prev, r)
    assert main(["--files", *files(tmp_path, copy, prev, r)]) == 2


def test_n5_resealed_hashes_with_a_wrong_header_body_hash(trio):
    copy, prev, r = trio
    bad = copy.replace(sha(NEW.encode()).encode(), b"0" * 64)
    r = C.deepcopy(r)
    r["hashes"]["file_sha256"]["value"] = sha(bad)
    r["alert"]["prefix"] = sha(bad)[:16]
    out = recheck(bad, prev, r)
    assert out["result"] == "MISMATCH" and "body hash" in out["reason"]
