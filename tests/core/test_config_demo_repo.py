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


BAD = ["owner", "a/b/c", "/name", "owner/", "ow ner/x", "o/n;rm", "", "https://github.com/o/n",
       "../..", "./..", ".x/y", "a_b/c", "o" * 40 + "/n", "o/.git", "-x/y", "..x/y", "a.b/c",
       "owner/" + "n" * 101, "owner/..", "owner/a..b"]


@pytest.mark.parametrize("bad", BAD)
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


def test_max_lengths_pass():
    v = "o" * 39 + "/" + "n" * 100
    config.set_value("demo_repo", v)
    assert config.load().demo_repo == v


def test_core_and_release_check_repo_agree():
    from pagelog.release import sources
    for v in BAD + ["owner/name", "some-owner/demo.repo_1", "o" * 39 + "/" + "n" * 100]:
        outcomes = []
        for fn in (config.check_repo, sources.check_repo):
            try:
                outcomes.append(fn(v))
            except ValueError:
                outcomes.append(None)
        assert outcomes[0] == outcomes[1], v
