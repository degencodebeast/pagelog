"""Q-07-4 B: a lost previous copy gives a new baseline AND one alert (ledger `baseline_lost`).
The Box restore is not part of this build (see Q-07e-3)."""
from pathlib import Path

import pytest

from watch_helpers import FIX

BASE = (FIX / "page_base.md").read_text()


@pytest.mark.parametrize("damage", ["delete", "corrupt"])
def test_lost_baseline_sends_one_alert_and_takes_a_new_baseline(world, damage):
    world.page(BASE)
    first = world.run_check()[0]
    assert not world.alerts
    p = Path(world.home) / "cache" / "demo" / first["copy_filename"]
    p.unlink() if damage == "delete" else p.write_bytes(b"damaged")
    r = world.run_check()[0]
    assert r["verdict"] == "FIRST COPY"
    assert len(world.alerts) == 1
    assert "baseline lost, new baseline taken" in world.alerts[0]["rule"]
    assert r["alert"] is not None
    assert [e for e in world.ledger() if e["event"] == "baseline_lost"]
    assert world.run_check()[0]["verdict"] == "NO CHANGE"
    assert len(world.alerts) == 1        # no repeat


def test_replays_with_a_lost_copy_send_no_alert_and_write_no_baseline_lost_line(world, tmp_path):
    world.page(BASE)
    first = world.run_check()[0]
    (Path(world.home) / "cache" / "demo" / first["copy_filename"]).unlink()
    f = tmp_path / "saved.md"
    f.write_text(BASE)
    for _ in range(3):
        world.run_check(replay=str(f))
    assert world.alerts == []
    assert not [e for e in world.ledger() if e["event"] == "baseline_lost"]
