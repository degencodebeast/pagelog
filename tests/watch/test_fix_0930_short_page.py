"""Q-07-3 d: a body under 200 non-space characters is UNKNOWN; the reason gives the number;
a first check with a short page saves no baseline."""
from pathlib import Path

from watch_helpers import FIX
from pagelog.watch import fetching

BASE = (FIX / "page_base.md").read_text()


def test_the_minimum_is_200_non_space_characters():
    assert fetching.MIN_BODY_CHARS == 200


def test_short_page_is_unknown_with_the_real_number(world):
    body = "x" * 87 + "   \n \t  " + " " * 400      # 87 non-space chars, much white space
    world.page(body)
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["rule"] == "page too short: 87 chars"
    assert len(world.alerts) == 1 and world.alerts[0]["verdict"] == "UNKNOWN"


def test_first_check_with_a_short_page_saves_no_baseline(world):
    world.page("short page")
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["copy_filename"] is None
    assert not (Path(world.home) / "baseline" / "demo.json").exists()
    assert not list((Path(world.home) / "cache" / "demo").glob("*.copy.md"))
    world.page(BASE)
    assert world.run_check()[0]["verdict"] == "FIRST COPY"


def test_exactly_200_non_space_characters_is_enough(world):
    world.page("y" * 200)
    assert world.run_check()[0]["verdict"] == "FIRST COPY"
