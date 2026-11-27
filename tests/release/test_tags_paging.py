"""TC86: the tag list is read page by page (100 a page, at most 20 pages). Three cases stay
apart: read and empty, refused or failed, over the cap."""
from release_world import REPLAY, axios_script
from pagelog import release
from pagelog.core.interfaces import WatchConfig

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
NO_LIST = "note: no tag list was read, so the tag rule did not run"
EMPTY = "note: the repository has no tags; the tag rule gives a note, not a flag"
TOO_MANY = "tag list not used: too many tags (more than 2000)"


def filler(n):
    return [f"x{i}" for i in range(n)]


def replay(world):
    world.script = axios_script()
    return release.dispatch(AXIOS, replay=str(REPLAY))


def test_target_tag_only_on_page_3_gives_no_no_matching_tag_flag(world):
    world.tags = filler(200) + ["v1.14.1"] + world.tags
    r = replay(world)
    assert "no_matching_tag" not in r["package"]["rules_fired"]
    assert r["tags"] == world.tags
    assert any("/tags?per_page=100&page=3" in c for c in world.calls)
    assert not any("/tags?per_page=100&page=4" in c for c in world.calls)
    assert f"tags read: 3 pages, {len(world.tags)} tags" in r["package"]["evidence"]


def test_read_and_empty_gives_the_no_tags_note(world):
    world.tags = []
    r = replay(world)
    assert r["tags"] == [] and "no_matching_tag" not in r["package"]["rules_fired"]
    ev = r["package"]["evidence"]
    assert EMPTY in ev and NO_LIST not in ev and TOO_MANY not in ev
    assert "tags read: 1 pages, 0 tags" in ev


def test_refused_page_2_gives_no_partial_list_and_no_too_many_line(world):
    world.tags = filler(150) + ["v1.14.1"]
    world.refuse[r"/tags\?per_page=100&page=2$"] = "endpoint is not in allowed list"
    r = replay(world)
    assert r["tags"] is None and r["refusals"][0]["layer"] == "our_allow_list"
    ev = r["package"]["evidence"]
    assert NO_LIST in ev and TOO_MANY not in ev
    assert not any(e.startswith("tags read:") for e in ev)


def test_failed_page_2_gives_no_partial_list_and_no_too_many_line(world):
    world.tags = filler(150) + ["v1.14.1"]
    world.refuse[r"/tags\?per_page=100&page=2$"] = "some other body"   # 403, unknown body: Unknown
    r = replay(world)
    assert r["tags"] is None and not r["refusals"]
    ev = r["package"]["evidence"]
    assert NO_LIST in ev and TOO_MANY not in ev
    assert not any(e.startswith("tags read:") for e in ev)


def test_over_the_cap_is_unknown_too_many_tags_and_the_check_is_not_marked(world, monkeypatch):
    world.tags = filler(2100) + ["v1.14.1"]
    world.script = axios_script()
    r1 = release.dispatch(AXIOS)
    assert r1["tags"] is None and "no_matching_tag" not in r1["package"]["rules_fired"]
    ev = r1["package"]["evidence"]
    assert TOO_MANY in ev and NO_LIST in ev
    assert not any(e.startswith("tags read:") for e in ev)
    assert not any("/tags?per_page=100&page=22" in c for c in world.calls)
    # not marked: the same target with the same rules is checked again, not NO CHANGE
    world.tags = ["v1.14.1", "v1.14.0"]
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:40:00Z")
    world.script = axios_script()
    r2 = release.dispatch(AXIOS)
    assert r2["verdict"] != "NO CHANGE"
    assert r2["package"]["rules_fired"] == r1["package"]["rules_fired"]


def test_exactly_2000_tags_reads_an_empty_page_21_and_uses_the_list(world):
    world.tags = filler(1999) + ["v1.14.1"]
    r = replay(world)
    assert r["tags"] == world.tags and "no_matching_tag" not in r["package"]["rules_fired"]
    ev = r["package"]["evidence"]
    assert "tags read: 21 pages, 2000 tags" in ev and TOO_MANY not in ev
    assert any("/tags?per_page=100&page=21" in c for c in world.calls)


def test_2001_tags_is_too_many(world):
    world.tags = filler(2000) + ["v1.14.1"]
    r = replay(world)
    assert r["tags"] is None
    ev = r["package"]["evidence"]
    assert TOO_MANY in ev and NO_LIST in ev
    assert not any(e.startswith("tags read:") for e in ev)
