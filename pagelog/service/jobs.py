"""Child jobs under one Sprite Task hold (Tasks API on the management socket).

One Task per job, held with the heartbeat pattern from the Sprites docs ("Keeping Sprites
running"): a 5-minute expiry, refreshed every 60 seconds while the job runs, deleted at the end.
If the service dies, the Task expires on its own within minutes. If the hold cannot be made,
the job does not run: one ledger line with status `missed`, no paid call. A job that exits
with code 0 gives `done`; a non-zero exit, a crash of the runner or the time limit gives
`failed`; a job killed at its time limit also gets one line `{"event": "job_killed", "job",
"what": "UNKNOWN: <job> killed at the 50 min limit"}` (Q-12-12). The Task is deleted in every
case.

Each child runs in its own process group (session), so a kill reaches its own children (npm).
Jobs run in daemon threads that this module owns (`background`), not in Starlette background
tasks, so uvicorn never waits for a job before shutdown (review D2). On a clean service stop
(SIGTERM) the app's lifespan calls `stop_all`: it kills every running group, and each job
thread still writes its end line (`failed`, exit "stopped", unless the child exited 0) and deletes its Task before
`stop_all` returns (it waits up to STOP_WAIT_S). If the service process itself crashes, no code runs: the child keeps running with no heartbeat, its Task
expires within 5 minutes, and the Sprite may then pause and stop the job mid-way; its slot has
no end line, so the next `/cron` call writes `recovered`.

Source, Fly.io Sprites docs, "Keeping Sprites running" (docs.fly.io/sprites/keeping-sprites-running):
- "All Tasks API calls go to the management socket at `/.sprite/api.sock`. Plain HTTP, JSON
  body, virtual host `sprite`."
- "POST /v1/tasks { "name": "my-task", "expire": "1h" }": "`expire` is seconds (integer) or a
  duration string (`"30m"`, `"1h"`). Maximum is 1 hour ... Returns 201 on success, 409 if the
  name is taken."
- "PUT /v1/tasks/:name { "expire": "1h" }": "Either form creates the task or refreshes its
  expiry. Returns 200."
- "curl --unix-socket /.sprite/api.sock -X DELETE http://sprite/v1/tasks/agent" releases it.
- Heartbeat: "a short expiry, refreshed on a shorter interval, deleted on exit. If the process
  crashes without cleaning up, the task expires on its own"; "A 5-minute expiry refreshed
  every minute is a reasonable default".
"""
from __future__ import annotations

import http.client
import os
import signal
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from pagelog.core import interfaces as I

SOCK = "/.sprite/api.sock"
EXPIRE = "5m"
BEAT_S = 60
TIMEOUT_S = 50 * 60  # Q-12-12: cron and approve jobs are killed after 50 minutes
PAGELOG = str(Path(sys.executable).with_name("pagelog"))  # <venv>/bin/pagelog (TC60)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("sprite", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def _tasks(method: str, path: str, body: dict | None = None, timeout: float = 10) -> int:
    """One Tasks API call. Any failure, including a reply that is not HTTP, is an OSError."""
    conn = _UnixConnection(SOCK, timeout)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     {"Content-Type": "application/json"} if body is not None else {})
        return conn.getresponse().status
    except http.client.HTTPException as e:
        raise OSError(f"Tasks API reply is not HTTP: {type(e).__name__}") from None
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
            status = _tasks("PUT", f"/v1/tasks/{name}", {"expire": EXPIRE})
            if status != 200:
                raise OSError(f"Tasks API answered {status}")
        except OSError as e:  # the next beat tries again; the Task expires if none gets through
            I.ledger_append({"event": "task_beat_failed", "task": name, "why": str(e)[:200]})


def release(name: str) -> None:
    """While the service stops, a stuck socket may hold this call only 2 s (N8)."""
    try:
        _tasks("DELETE", f"/v1/tasks/{name}", timeout=2 if _STOPPING.is_set() else 10)
    except OSError:
        pass  # the hold expires on its own


_CHILDREN: set[subprocess.Popen] = set()
_THREADS: set[threading.Thread] = set()
_CHILDREN_LOCK = threading.Lock()
_STOPPING = threading.Event()
STOP_WAIT_S = 10
IN_THREAD = True  # tests set False to run a job inline


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _spawn(args: list[str]) -> subprocess.Popen:
    """Start `pagelog <args>` in its own session. Raises OSError when it cannot start."""
    p = subprocess.Popen([PAGELOG, *args], start_new_session=True)
    with _CHILDREN_LOCK:
        _CHILDREN.add(p)
    return p


def _wait(p: subprocess.Popen) -> int | str:
    try:
        code = p.wait(timeout=TIMEOUT_S)
        _kill(p)  # the job ended: anything it left running in its group goes too
        return "stopped" if _STOPPING.is_set() and code != 0 else code  # Q-13b-9 (c): exit 0 stays 0
    except subprocess.TimeoutExpired:
        _kill(p)
        p.wait()
        return "timeout"
    finally:
        with _CHILDREN_LOCK:
            _CHILDREN.discard(p)


def background(fn: Callable[..., None], *args: Any) -> None:
    """Run `fn(*args)` in a daemon thread this module tracks, so the HTTP answer goes out at
    once and a service stop does not wait for the job."""
    if not IN_THREAD:
        fn(*args)
        return

    def body() -> None:
        try:
            fn(*args)
        finally:
            with _CHILDREN_LOCK:
                _THREADS.discard(threading.current_thread())
    t = threading.Thread(target=body, daemon=True)
    with _CHILDREN_LOCK:
        _THREADS.add(t)
    t.start()


def stop_all() -> None:
    """Kill every running child group, then wait (at most STOP_WAIT_S) for the job threads to
    write their end lines and delete their Tasks. The app calls this on shutdown."""
    _STOPPING.set()
    with _CHILDREN_LOCK:
        running, threads = list(_CHILDREN), list(_THREADS)
    for p in running:
        _kill(p)
    deadline = time.monotonic() + STOP_WAIT_S
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


SPAWN: Callable[[list[str]], Any] = _spawn  # tests replace these
WAIT: Callable[[Any], int | str] = _wait
HOLD: Callable[[str], None] = hold
BEAT: Callable[[str, threading.Event], None] = beat
RELEASE: Callable[[str], None] = release


class NotStarted(Exception):
    """The Task hold or the child process could not start; the ledger line is written.
    `reason` is "missed" (no hold) or "failed to start" (no process)."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def start(event: str, job: str, name: str, args: list[str]) -> Any:
    """Hold the Task, then start `pagelog <args>`. Returns the process for `finish`.
    No hold, or the service is stopping: status `missed`. No process: the hold is released,
    status `failed` with exit "not started". All raise NotStarted."""
    if _STOPPING.is_set():
        I.ledger_append({"event": event, "job": job, "status": "missed",
                         "why": "the service is stopping"})
        raise NotStarted("missed", "the service is stopping")
    try:
        HOLD(name)
    except OSError as e:
        I.ledger_append({"event": event, "job": job, "status": "missed", "why": str(e)[:200]})
        raise NotStarted("missed", str(e)) from None
    try:
        return SPAWN(args)
    except OSError as e:
        RELEASE(name)
        I.ledger_append({"event": event, "job": job, "status": "failed", "exit": "not started",
                         "why": str(e)[:200]})
        raise NotStarted("failed to start", str(e)) from None


def finish(event: str, job: str, name: str, proc: Any) -> int | str:
    """Beat while the job runs, write the end line, then release the Task. The end line goes
    first, so a slow DELETE during a stop cannot lose it (N8)."""
    stop = threading.Event()
    beating = threading.Thread(target=BEAT, args=(name, stop), daemon=True)
    beating.start()
    code: int | str = "error"
    raised: BaseException | None = None
    try:
        code = WAIT(proc)
    except BaseException as e:  # waiting failed: the slot is failed, the Task still goes
        code, raised = f"error: {type(e).__name__}", e
    stop.set()
    beating.join(2 if _STOPPING.is_set() else 15)  # a PUT in flight must not re-create the Task
    try:
        I.ledger_append({"event": event, "job": job,
                         "status": "done" if code == 0 else "failed", "exit": code})
        if code == "timeout":
            I.ledger_append({"event": "job_killed", "job": job, "what":
                             f"UNKNOWN: {job} killed at the {TIMEOUT_S / 60:g} min limit"})
    finally:
        RELEASE(name)
    if raised is not None and not isinstance(raised, Exception):
        raise raised  # KeyboardInterrupt, SystemExit: after the end line (N10)
    return code


def run(event: str, job: str, name: str, args: list[str]) -> None:
    """`start` then `finish`; a job that did not start has its ledger line already."""
    try:
        proc = start(event, job, name, args)
    except NotStarted:
        return
    finish(event, job, name, proc)
