import pytest

from watch_helpers import CHAT_ID
from pagelog import watch
from pagelog.core import config
from pagelog.core.interfaces import WatchConfig


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))


def test_add_list_remove_never_shows_the_chat_id():
    config.set_value("chat_id", CHAT_ID)
    watch.add(WatchConfig(slug="azure", url="https://a.test/p", render_wait_ms=3000,
                          section_start="Flex", region_note="not marked"))
    watch.add(WatchConfig(slug="axios", kind="npm", npm_package="axios"))
    listed = watch.list_watches()
    assert [w["slug"] for w in listed] == ["azure", "axios"]
    assert listed[0]["render_wait_ms"] == 3000 and listed[0]["section_start"] == "Flex"
    assert CHAT_ID not in str(listed) and "chat" not in str(listed)
    watch.remove("azure")
    assert [w["slug"] for w in watch.list_watches()] == ["axios"]
    assert config.load().chat_id == CHAT_ID    # remove keeps the rest of the file


def test_add_twice_remove_unknown_and_bad_slug_fail():
    watch.add(WatchConfig(slug="a", url="https://a.test"))
    with pytest.raises(ValueError):
        watch.add(WatchConfig(slug="a", url="https://a.test"))
    with pytest.raises(ValueError):
        watch.remove("nope")
    with pytest.raises(ValueError):
        watch.add(WatchConfig(slug="Bad Slug"))
