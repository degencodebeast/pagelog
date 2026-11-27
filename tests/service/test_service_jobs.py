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
    assert out["code"] == "stopped" and not jobs._CHILDREN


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


SERVER = """
import hashlib, os, sys
os.environ["PAGELOG_HOME"] = {home!r}
os.environ["PAGELOG_NOW"] = "2026-11-27T10:00:30+00:00"
from pagelog.core import secrets
secrets.set_hash("cron", hashlib.sha256(b"k").hexdigest())
from pagelog.service import jobs
jobs.PAGELOG = {fake!r}
jobs.HOLD = lambda n: None
jobs.BEAT = lambda n, s: s.wait()
jobs.RELEASE = lambda n: print("RELEASE", n, flush=True)
import uvicorn
uvicorn.run("pagelog.service.app:app", host="127.0.0.1", port={port}, log_level="warning")
"""


def _alive(pid):
    import os
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, TypeError):
        return False


def test_sigterm_stops_uvicorn_and_its_jobs_at_once(tmp_path):
    """D2: a job runs in a thread the app owns, so uvicorn does not wait for it; the lifespan
    stop kills the child group, and the job still writes its end line and releases its Task."""
    import json
    import os
    import signal
    import socket
    import subprocess
    import urllib.request
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    fake = tmp_path / "pagelog"
    fake.write_text(f"#!/bin/sh\necho $$ > {tmp_path}/child.pid\nsleep 120 &\n"
                    f"echo $! > {tmp_path}/grand.pid\nwait\n")
    fake.chmod(0o755)
    home = tmp_path / "home"
    server = tmp_path / "server.py"
    server.write_text(SERVER.format(home=str(home), fake=str(fake), port=port))
    log = open(tmp_path / "uv.log", "w")
    env = {k: v for k, v in os.environ.items() if k != "PAGELOG_HOME"}
    uv = subprocess.Popen([sys.executable, str(server)], stdout=log, stderr=subprocess.STDOUT,
                          cwd=str(Path(__file__).parents[2]), env=env)

    def pid(name):
        try:
            return int((tmp_path / name).read_text().strip())
        except (OSError, ValueError):
            return None
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/pagelog.css", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/cron?job=summary", method="POST",
                                     headers={"X-Pagelog-Cron": "k"})
        assert urllib.request.urlopen(req, timeout=5).status == 202
        for _ in range(100):
            if pid("grand.pid"):
                break
            time.sleep(0.05)
        child, grand = pid("child.pid"), pid("grand.pid")
        assert _alive(child) and _alive(grand)
        uv.send_signal(signal.SIGTERM)
        uv.wait(timeout=8)  # before D2 uvicorn waited for the job: up to 50 minutes
        for _ in range(40):
            if not (_alive(child) or _alive(grand)):
                break
            time.sleep(0.05)
        assert not _alive(child) and not _alive(grand)
        lines = [json.loads(x) for x in (home / "ledger.jsonl").read_text().splitlines()]
        slots = [(x["status"], x.get("exit")) for x in lines if x["event"] == "slot"]
        assert slots == [("started", None), ("failed", "stopped")]
        log.close()
        assert "RELEASE pagelog-summary-" in (tmp_path / "uv.log").read_text()
    finally:
        if uv.poll() is None:
            uv.kill()
            uv.wait()
        for p in (pid("grand.pid"), pid("child.pid")):
            if p and _alive(p):
                os.kill(p, signal.SIGKILL)
        log.close()


def _join_jobs():
    for t in list(jobs._THREADS):
        t.join(10)
    assert not jobs._THREADS


def test_threaded_cron_whose_hold_fails_ends_missed(client, ran, monkeypatch):
    """N11: the real thread path; a failed hold is a missed slot and frees the job."""
    from pagelog.core import interfaces
    from pagelog.service import app as service_app
    monkeypatch.setattr(jobs, "IN_THREAD", True)
    ran["hold_fails"] = True
    assert client.post("/cron", headers={"X-Pagelog-Cron": "cron-secret-for-tests"}).status_code == 202
    _join_jobs()
    slots = [x["status"] for x in interfaces.ledger_read("2026-11-27") if x["event"] == "slot"]
    assert slots == ["started", "missed"] and service_app._RUNNING == set()


def test_threaded_approve_starts_and_ends(client, ran, monkeypatch):
    from pagelog.core import cards, interfaces
    monkeypatch.setattr(jobs, "IN_THREAD", True)
    card = cards.create("demo-pkg/20261127T090000Z", {"package": "demo-pkg"})
    update = {"update_id": 3, "callback_query": {"id": "q", "data": f"approve:{card.id}",
                                                 "message": {"chat": {"id": "CHAT-ID-77001"}}}}
    r = client.post("/tg", json=update,
                    headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-for-tests"})
    assert r.json() == {"method": "answerCallbackQuery", "callback_query_id": "q"}
    _join_jobs()
    ends = [x["status"] for x in interfaces.ledger_read("2026-11-27") if x.get("job") == "approve"]
    assert ends == ["done"] and ran["args"] == [["approve", "--card", card.id]]
    assert ran["released"] == [f"pagelog-approve-{card.id}-20261127t100030z"]


def test_the_end_line_is_written_before_the_release(home, ran, monkeypatch):
    """N8: a slow DELETE at a stop cannot lose the end line."""
    from pagelog.core import interfaces
    seen = []
    monkeypatch.setattr(jobs, "RELEASE", lambda name: seen.append(
        [x["status"] for x in interfaces.ledger_read("2026-11-27")]))
    jobs.run("slot", "check", "pagelog-check-n8", ["check", "--all"])
    assert seen == [["done"]]


def test_release_waits_only_2_s_on_a_stuck_socket_while_stopping(monkeypatch):
    import socket
    sock = str(Path(tempfile.mkdtemp(dir="/tmp")) / "api.sock")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock)
    srv.listen(8)  # accepts, never answers
    monkeypatch.setattr(jobs, "SOCK", sock)
    jobs._STOPPING.set()
    try:
        t = time.monotonic()
        jobs.release("pagelog-check-x")
        assert time.monotonic() - t < 4
    finally:
        srv.close()


def test_no_job_starts_while_the_service_stops(client, ran):
    from pagelog.core import interfaces
    jobs._STOPPING.set()
    assert client.post("/cron", headers={"X-Pagelog-Cron": "cron-secret-for-tests"}).status_code == 202
    assert ran["args"] == [] and ran["holds"] == []
    lines = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "slot"]
    assert [(x["status"], x.get("why")) for x in lines] == [
        ("started", None), ("missed", "the service is stopping")]


def test_a_base_exception_still_writes_the_end_line(home, ran, monkeypatch):
    """N10."""
    from pagelog.core import interfaces

    def interrupted(proc):
        raise KeyboardInterrupt
    monkeypatch.setattr(jobs, "WAIT", interrupted)
    with pytest.raises(KeyboardInterrupt):
        jobs.run("slot", "check", "pagelog-check-n10", ["check", "--all"])
    line = [x for x in interfaces.ledger_read("2026-11-27") if x["event"] == "slot"][-1]
    assert (line["status"], line["exit"]) == ("failed", "error: KeyboardInterrupt")
    assert ran["released"] == ["pagelog-check-n10"]
