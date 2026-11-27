"""Q-07d-2 B: an npm check fails and the ledger cannot tell whether an alert went out: send the
UNKNOWN alert with "may repeat an earlier alert" and still write `check_failed`."""
from pathlib import Path

from pagelog import watch
from pagelog.core import config, home, interfaces

REPLAY = Path(__file__).parent.parent / "fixtures" / "13a" / "axios_replay.json"


def _setup(world, monkeypatch):
    config.set_value("watch.axios.slug", "axios")
    config.set_value("watch.axios.kind", "npm")
    config.set_value("watch.axios.npm_package", "axios")

    def boom(w, replay=None):
        raise RuntimeError("bad")
    monkeypatch.setattr(interfaces, "release_dispatch", boom)


def test_unreadable_ledger_sends_the_may_repeat_alert_and_writes_check_failed(world, monkeypatch):
    _setup(world, monkeypatch)
    with open(home() / "ledger.jsonl", "a") as fh:
        fh.write('{"utc": "2026-11-28T09:00:00+00:00", "day": "2026-11-28", "event": "al\n')
    out = watch.check("axios", str(REPLAY))
    assert [r["verdict"] for r in out] == ["UNKNOWN"]
    assert len(world.alerts) == 1 and "may repeat an earlier alert" in world.alerts[0]["rule"]
    assert '"event": "check_failed"' in (home() / "ledger.jsonl").read_text()


def test_a_readable_ledger_that_shows_no_alert_sends_the_plain_unknown(world, monkeypatch):
    _setup(world, monkeypatch)
    out = watch.check("axios", str(REPLAY))
    assert len(out) == 1 and "may repeat" not in world.alerts[0]["rule"]
