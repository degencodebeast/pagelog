"""The offline page-loop drive runs the ticket 15 chain (watch.job), with no network.
The drive runs in this process under the project's network guard (tests/conftest.py)."""
import importlib.util
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "verify_helper_offline", Path(__file__).resolve().parents[2] / ".claude/skills/verify/verify.py")
V = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V)


@pytest.fixture
def in_home(monkeypatch, tmp_path):
    """The drive reads $HOME for its throwaway home. Snapshot what it replaces."""
    from pagelog.core import gateway, store
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PAGELOG_HOME", raising=False)
    monkeypatch.setattr(gateway, "TRANSPORT", gateway.TRANSPORT)
    monkeypatch.setattr(store, "BOX", store.BOX)
    monkeypatch.delitem(sys.modules, "pagelog.check", raising=False)
    return tmp_path


def test_drive_calls_the_watch_job_and_not_the_old_route(in_home, monkeypatch, capsys):
    from pagelog import watch
    from pagelog.watch import job
    calls = []
    real = job.check

    def spy(*a, **kw):
        from pagelog.core import gateway, store
        assert gateway.TRANSPORT is not None and store.BOX is not None  # fakes set before watch
        calls.append(a or kw)
        return real(*a, **kw)

    monkeypatch.setattr(job, "check", spy)
    monkeypatch.setattr(watch, "check", spy)
    assert V.drive_page_loop() == 0
    assert len(calls) == 5  # first copy, cosmetic, wording, price, failed fetch
    assert "pagelog.check" not in sys.modules
    assert "watch.job chain" in capsys.readouterr().out


def test_drive_opens_no_non_loopback_socket(in_home, capsys):
    """tests/conftest.py fails the test on any non-loopback connect; the fakes answer every call."""
    assert V.drive_page_loop() == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out


def test_drive_raises_when_the_transport_or_box_is_not_a_fake(in_home, monkeypatch):
    """No network guard runs outside pytest, so the drive must stop itself before pagelog.watch."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration" / "page_loop"))
    import page_world
    from pagelog import watch
    from pagelog.core import gateway, store
    reached = []
    monkeypatch.setattr(watch, "check", lambda *a, **k: reached.append(a))
    for name, obj in (("TRANSPORT", gateway), ("BOX", store)):
        monkeypatch.setattr(page_world.World, "install", lambda self: self)  # installs no fakes
        monkeypatch.setattr(gateway, "TRANSPORT", object())
        monkeypatch.setattr(store, "BOX", object())
        monkeypatch.setattr(obj, name, None)
        with pytest.raises(RuntimeError, match="not a fake"):
            V.drive_page_loop()
    assert reached == []


def _state():
    import os
    from pagelog.core import gateway, interfaces, store
    from pagelog.watch import scoring
    env = {k: os.environ.get(k) for k in ("PAGELOG_HOME", "PAGELOG_NOW", "HOME", "NO_PROXY",
                                          "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                                          "PAGELOG_SAMPLE_DATA")}
    return {"path": list(sys.path), "transport": gateway.TRANSPORT, "box": store.BOX, "urls": gateway._urls,
            "score": scoring.score, "scan_run": interfaces.scan_run, "env": env}


def test_drive_restores_every_process_wide_value(in_home, monkeypatch):
    from pagelog.core import gateway
    monkeypatch.setenv("PAGELOG_NOW", "2026-01-01T00:00:00+00:00")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setattr(gateway, "_urls", {"box": "https://before.invalid"})
    monkeypatch.setattr(gateway, "TRANSPORT", object())
    before = _state()
    assert V.drive_page_loop() == 0
    assert _state() == before


def test_drive_restores_the_values_when_it_raises(in_home, monkeypatch):
    from pagelog import watch
    from pagelog.core import gateway
    monkeypatch.setattr(gateway, "_urls", {"box": "https://before.invalid"})
    before = _state()

    def boom(*a, **k):
        raise OSError("stop here")

    monkeypatch.setattr(watch, "check", boom)
    with pytest.raises(OSError):
        V.drive_page_loop()
    assert _state() == before
