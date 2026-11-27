"""Q-07-4 B: a lost previous copy gives a new baseline AND one alert (ledger `baseline_lost`).
The Box restore is not part of this build (see Q-07e-3)."""
from pathlib import Path

import pytest

from conftest import FIX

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
