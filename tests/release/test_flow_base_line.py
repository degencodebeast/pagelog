"""08d (Q-08d-1): the package receipt keeps the base line in a field of its own."""
from release_world import axios_script
from pagelog import release
from pagelog.core.interfaces import WatchConfig


def test_the_axios_replay_receipt_has_the_base_line_field(world):
    world.script = axios_script()
    r = release.dispatch(WatchConfig(slug="axios", kind="npm", npm_package="axios"))
    assert r["package"]["base_line"] == ("1.14.0: not judged by Pagelog before; "
                                         "matching tag: yes; trusted publisher: yes")
    assert r["package"]["base_line"] in r["package"]["evidence"]
