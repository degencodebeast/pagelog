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
    monkeypatch.setattr(jobs, "SPAWN", lambda args: args)
    monkeypatch.setattr(jobs, "WAIT", lambda proc: time.sleep(0.2) or 0)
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


def _boom(args):
    raise RuntimeError("runner broke")


@pytest.mark.parametrize("runner,status,exit_", [
    (lambda args: 0, "done", 0),
    (lambda args: 3, "failed", 3),
    (lambda args: "timeout", "failed", "timeout"),
    (_boom, "failed", "error: RuntimeError")])
def test_the_task_is_deleted_after_success_failure_and_timeout(
        tasks_api, monkeypatch, home, runner, status, exit_):
    from pagelog.core import interfaces
    seen, _ = tasks_api
    monkeypatch.setattr(jobs, "SPAWN", lambda args: args)
    monkeypatch.setattr(jobs, "WAIT", runner)
    jobs.run("slot", "check", "pagelog-check-z", ["check", "--all"])
    assert seen[-1][:2] == ("DELETE", "/v1/tasks/pagelog-check-z")
    line = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "slot"][-1]
    assert (line["status"], line["exit"]) == (status, exit_)


def test_a_failed_create_is_missed_and_runs_no_job(tasks_api, monkeypatch, home):
    from pagelog.core import interfaces
    seen, status = tasks_api
    status["post"] = 409
    ran = []
    monkeypatch.setattr(jobs, "SPAWN", lambda args: ran.append(args) or args)
    jobs.run("slot", "check", "pagelog-check-z", ["check", "--all"])
    assert ran == [] and [m for m, _, _ in seen] == ["POST"]
    assert [x["status"] for x in interfaces.ledger_read("2026-11-27")] == ["missed"]


def test_the_child_is_killed_at_its_time_limit(monkeypatch):
    monkeypatch.setattr(jobs, "PAGELOG", sys.executable)
    monkeypatch.setattr(jobs, "TIMEOUT_S", 0.3)
    t = time.monotonic()
    assert jobs._wait(jobs._spawn(["-c", "import time; time.sleep(30)"])) == "timeout"
    assert time.monotonic() - t < 10


@pytest.fixture
def slow_pagelog(monkeypatch, tmp_path):
    """A fake `pagelog` that sleeps; the real child runner; fake Task hold."""
    script = tmp_path / "pagelog"
    script.write_text("#!/bin/sh\nsleep 30\n")
    script.chmod(0o755)
    released = []
    monkeypatch.setattr(jobs, "PAGELOG", str(script))
    monkeypatch.setattr(jobs, "HOLD", lambda name: None)
    monkeypatch.setattr(jobs, "BEAT", lambda name, stop: None)
    monkeypatch.setattr(jobs, "RELEASE", released.append)
    monkeypatch.setattr(jobs, "TIMEOUT_S", 0.3)
    return released


def _killed_lines(job):
    from pagelog.core import interfaces
    lines = interfaces.ledger_read("2026-11-27")
    return ([x for x in lines if x.get("job") == job and x.get("status") == "failed"],
            [x for x in lines if x["event"] == "job_killed" and x["job"] == job])


def test_a_cron_job_is_killed_at_its_limit(client, slow_pagelog):
    assert client.post("/cron", headers={"X-Pagelog-Cron": "cron-secret-for-tests"}).status_code == 202
    failed, killed = _killed_lines("check")
    assert failed[0]["exit"] == "timeout" and failed[0]["event"] == "slot"
    assert killed[0]["what"] == "UNKNOWN: check killed at the 0.005 min limit"
    assert slow_pagelog == ["pagelog-check-20261127t100030z"]


def test_an_approve_job_is_killed_at_its_limit(client, slow_pagelog):
    from pagelog.core import cards
    card = cards.create("demo-pkg/20261127T090000Z", {"package": "demo-pkg"})
    update = {"update_id": 1, "callback_query": {"id": "q", "data": f"approve:{card.id}",
                                                 "message": {"chat": {"id": "CHAT-ID-77001"}}}}
    r = client.post("/tg", json=update,
                    headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-for-tests"})
    assert r.status_code == 200
    failed, killed = _killed_lines("approve")
    assert failed[0]["event"] == "approve_job" and failed[0]["exit"] == "timeout"
    assert killed[0]["what"].startswith("UNKNOWN: approve killed at the")
    assert slow_pagelog == [f"pagelog-approve-{card.id}-20261127t100030z"]


def test_the_default_limit_is_50_minutes():
    assert jobs.TIMEOUT_S == 50 * 60


def test_stop_all_kills_a_running_child_group(slow_pagelog, monkeypatch):
    monkeypatch.setattr(jobs, "TIMEOUT_S", 30)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("code", jobs._wait(jobs._spawn([]))))
    t.start()
    for _ in range(100):
        if jobs._CHILDREN:
            break
        time.sleep(0.02)
    jobs.stop_all()
    t.join(10)
    assert out["code"] == -9 and not jobs._CHILDREN


@pytest.fixture
def garbage_api(monkeypatch):
    """A Tasks API socket that answers with bytes that are not HTTP (review D1)."""
    import socket
    sock = str(Path(tempfile.mkdtemp(dir="/tmp")) / "api.sock")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock)
    srv.listen(8)

    def serve():
        while True:
            try:
                k, _ = srv.accept()
            except OSError:
                return
            k.recv(65536)
            k.sendall(b"NOT-HTTP\r\n\r\n")
            k.close()
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(jobs, "SOCK", sock)
    yield
    srv.close()


def test_a_reply_that_is_not_http_is_an_oserror_everywhere(garbage_api, home, monkeypatch):
    from pagelog.core import interfaces
    with pytest.raises(OSError):
        jobs.hold("pagelog-check-x")
    jobs.release("pagelog-check-x")  # no raise
    monkeypatch.setattr(jobs, "BEAT_S", 0.02)
    stop = threading.Event()
    t = threading.Thread(target=jobs.beat, args=("pagelog-check-x", stop))
    t.start()
    time.sleep(0.15)
    stop.set()
    t.join(5)
    lines = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "task_beat_failed"]
    assert lines and lines[0]["task"] == "pagelog-check-x" and lines[0]["why"]


def test_not_http_on_approve_reopens_the_card_and_cron_misses(garbage_api, client):
    from pagelog.core import cards, interfaces
    card = cards.create("demo-pkg/20261127T090000Z", {"package": "demo-pkg"})
    update = {"update_id": 9, "callback_query": {"id": "q", "data": f"approve:{card.id}",
                                                 "message": {"chat": {"id": "CHAT-ID-77001"}}}}
    r = client.post("/tg", json=update,
                    headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-for-tests"})
    assert r.status_code == 200 and r.json()["text"] == "Could not start. Tap Approve again."
    assert cards.get(card.id).state == "pending"
    assert client.post("/cron?job=summary",
                       headers={"X-Pagelog-Cron": "cron-secret-for-tests"}).status_code == 202
    slots = [x["status"] for x in interfaces.ledger_read("2026-11-27") if x["event"] == "slot"]
    assert slots == ["started", "missed"]


def test_a_normal_exit_also_ends_what_the_job_left_running(tmp_path, monkeypatch):
    import os
    pidfile = tmp_path / "pid"
    script = tmp_path / "pagelog"
    script.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pidfile}\nexit 0\n")
    script.chmod(0o755)
    monkeypatch.setattr(jobs, "PAGELOG", str(script))
    assert jobs._wait(jobs._spawn([])) == 0
    pid = int(pidfile.read_text())
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the grandchild still runs")
