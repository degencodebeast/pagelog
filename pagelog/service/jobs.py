"""Child jobs under one Sprite Task hold (Tasks API on the management socket).

One Task per job, held with the heartbeat pattern from the Sprites docs ("Keeping Sprites
running"): a 5-minute expiry, refreshed every 60 seconds while the job runs, deleted at the end.
If the service dies, the Task expires on its own within minutes. If the hold cannot be made,
the job does not run: one ledger line with status `missed`, no paid call.
"""
from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from pagelog.core import interfaces as I

SOCK = "/.sprite/api.sock"
EXPIRE = "5m"
BEAT_S = 60
TIMEOUT_S = 30 * 60  # no job runs longer
PAGELOG = str(Path(sys.executable).with_name("pagelog"))  # <venv>/bin/pagelog (TC60)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str):
        super().__init__("sprite", timeout=10)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(10)
        self.sock.connect(self.path)


def _tasks(method: str, path: str, body: dict | None = None) -> int:
    conn = _UnixConnection(SOCK)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     {"Content-Type": "application/json"} if body is not None else {})
        return conn.getresponse().status
    finally:
        conn.close()


def hold(name: str) -> None:
    """Create the Task. Raises OSError when the Tasks API does not answer 201."""
    status = _tasks("POST", "/v1/tasks", {"name": name, "expire": EXPIRE})
    if status != 201:
        raise OSError(f"Tasks API answered {status}")


def beat(name: str, stop: threading.Event) -> None:
    """Refresh the Task every BEAT_S seconds until `stop` is set."""
    while not stop.wait(BEAT_S):
        try:
            _tasks("PUT", f"/v1/tasks/{name}", {"expire": EXPIRE})
        except OSError:
            pass  # the next beat tries again; the Task expires if none gets through


def release(name: str) -> None:
    try:
        _tasks("DELETE", f"/v1/tasks/{name}")
    except OSError:
        pass  # the hold expires on its own


def _child(args: list[str]) -> int | str:
    try:
        return subprocess.run([PAGELOG, *args], timeout=TIMEOUT_S).returncode
    except subprocess.TimeoutExpired:
        return "timeout"


RUN: Callable[[list[str]], int | str] = _child  # tests replace it
HOLD: Callable[[str], None] = hold
BEAT: Callable[[str, threading.Event], None] = beat
RELEASE: Callable[[str], None] = release


def run(event: str, job: str, name: str, args: list[str]) -> None:
    """Hold, run `pagelog <args>`, release; ledger lines `{event, job, status}`."""
    try:
        HOLD(name)
    except OSError as e:
        I.ledger_append({"event": event, "job": job, "status": "missed", "why": str(e)[:200]})
        return
    stop = threading.Event()
    beating = threading.Thread(target=BEAT, args=(name, stop), daemon=True)
    beating.start()
    try:
        code = RUN(args)
    finally:
        stop.set()
        beating.join(15)  # a PUT in flight must not re-create the Task after the DELETE
        RELEASE(name)
    I.ledger_append({"event": event, "job": job, "status": "done", "exit": code})
