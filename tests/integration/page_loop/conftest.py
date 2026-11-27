"""One page-loop world for the integration tests (see page_world.py)."""
import pytest
from starlette.testclient import TestClient

from page_world import (CHAT, CONNECTIONS, CRON_KEY, FILL, FIX, PAGE_A, RUN_OK, TESTS,  # noqa: F401
                        World)
from pagelog.core import gateway
from pagelog.service import app as service_app
from pagelog.service import jobs


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path).install()
    service_app.LIMITS = service_app.Limits()
    yield w
    gateway.reset()


@pytest.fixture
def client(world):
    return TestClient(service_app.app)


@pytest.fixture
def cron_runs_check(world, monkeypatch):
    """`/cron` runs inline; the child job is the real `pagelog` command code in this process,
    not a process. The Task hold is a recorder."""
    from pagelog import cli
    seen = {"holds": [], "exit": []}
    monkeypatch.setattr(jobs, "IN_THREAD", False)
    monkeypatch.setattr(jobs, "_STOPPING", jobs.threading.Event())
    monkeypatch.setattr(jobs, "HOLD", lambda name: seen["holds"].append(name))
    monkeypatch.setattr(jobs, "BEAT", lambda name, stop: None)
    monkeypatch.setattr(jobs, "RELEASE", lambda name: None)
    monkeypatch.setattr(jobs, "SPAWN", lambda args: args)
    monkeypatch.setattr(jobs, "WAIT", lambda args: seen["exit"].append(cli.main(args)) or seen["exit"][-1])
    return seen
