import pytest

from pagelog.core import config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    return tmp_path


def test_default_is_empty():
    assert config.load().demo_repo == ""


def test_set_and_read_back():
    config.set_value("demo_repo", "some-owner/demo.repo_1")
    assert config.load().demo_repo == "some-owner/demo.repo_1"


@pytest.mark.parametrize("bad", ["owner", "a/b/c", "/name", "owner/", "ow ner/x", "o/n;rm", "", "https://github.com/o/n",
                                 "../name", "./name", "owner/.", "owner/..", "owner/...",
                                 "o" * 101 + "/name", "owner/" + "n" * 101])
def test_bad_form_refused_and_file_unchanged(home, bad):
    config.set_value("chat_id", "1")
    before = (home / "config.toml").read_bytes()
    with pytest.raises(ValueError, match="owner/name"):
        config.set_value("demo_repo", bad)
    assert (home / "config.toml").read_bytes() == before


def test_bad_form_creates_no_file(home):
    with pytest.raises(ValueError):
        config.set_value("demo_repo", "nope")
    assert not (home / "config.toml").exists()


def test_exactly_100_chars_passes():
    config.set_value("demo_repo", "o" * 100 + "/" + "n" * 100)
    assert config.load().demo_repo == "o" * 100 + "/" + "n" * 100
