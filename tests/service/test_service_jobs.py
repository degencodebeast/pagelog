"""The Task hold on the Sprite management socket, and the child job command (TC60)."""
import http.server
import json
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from pagelog.service import jobs


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


@pytest.fixture
def tasks_api(monkeypatch):
    seen, status = [], {"post": 201}

    class Handler(http.server.BaseHTTPRequestHandler):
        def _reply(self, code):
            n = int(self.headers.get("Content-Length") or 0)
            seen.append((self.command, self.path, json.loads(self.rfile.read(n)) if n else None))
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self._reply(status["post"])

        def do_PUT(self):
            self._reply(200)

        def do_DELETE(self):
            self._reply(200)

        def log_message(self, *a):
            pass

    sock = str(Path(tempfile.mkdtemp(dir="/tmp")) / "api.sock")  # short: AF_UNIX path limit
    server = _Server(sock, Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(jobs, "SOCK", sock)
    yield seen, status
    server.shutdown()
    server.server_close()


def test_hold_creates_and_release_deletes_one_task(tasks_api):
    seen, _ = tasks_api
    jobs.hold("pagelog-check-x")
    jobs.release("pagelog-check-x")
    assert seen == [("POST", "/v1/tasks", {"name": "pagelog-check-x", "expire": "5m"}),
                    ("DELETE", "/v1/tasks/pagelog-check-x", None)]


def test_the_hold_beats_while_the_job_runs_and_ends_with_it(tasks_api, monkeypatch, home):
    seen, _ = tasks_api
    monkeypatch.setattr(jobs, "BEAT_S", 0.02)
    monkeypatch.setattr(jobs, "RUN", lambda args: time.sleep(0.2) or 0)
    jobs.run("slot", "check", "pagelog-check-y", ["check", "--all"])
    calls = [(m, p) for m, p, _ in seen]
    assert calls[0] == ("POST", "/v1/tasks") and calls[-1] == ("DELETE", "/v1/tasks/pagelog-check-y")
    beats = [b for m, p, b in seen if m == "PUT"]
    assert beats and all(b == {"expire": "5m"} for b in beats)
    n = len(seen)
    time.sleep(0.1)
    assert len(seen) == n  # no beat after the job ended


def test_hold_refused_raises(tasks_api):
    _, status = tasks_api
    status["post"] = 409
    with pytest.raises(OSError):
        jobs.hold("pagelog-check-x")


def test_child_job_is_the_venv_pagelog_never_uv():
    assert jobs.PAGELOG == str(Path(sys.executable).with_name("pagelog"))
    assert "uv" not in Path(jobs.PAGELOG).name
