import pytest

from pagelog.core import config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    return tmp_path


def test_missing_file_gives_defaults():
    cfg = config.load()
    assert cfg.watches == () and cfg.chat_id == "" and cfg.day_cap_usd == 0.10


def test_set_and_load():
    config.set_value("chat_id", "12345")
    config.set_value("day_cap_usd", "0.25")
    config.set_value("video_url", "https://example.com/v")
    config.set_value("watch.pricing.url", "https://example.com/pricing")
    config.set_value("watch.pricing.region_note", "US only")
    config.set_value("watch.left-pad.kind", "npm")
    config.set_value("watch.left-pad.npm_package", "left-pad")
    config.set_value("watch.pricing.render_wait_ms", "500")
    cfg = config.load()
    assert (cfg.chat_id, cfg.day_cap_usd, cfg.video_url) == ("12345", 0.25, "https://example.com/v")
    by = {w.slug: w for w in cfg.watches}
    assert by["pricing"].kind == "page" and by["pricing"].region_note == "US only"
    assert by["pricing"].render_wait_ms == 500
    assert by["left-pad"].kind == "npm" and by["left-pad"].npm_package == "left-pad"


def test_file_is_private(home):
    config.set_value("chat_id", "1")
    assert (home / "config.toml").stat().st_mode & 0o777 == 0o600


def test_bad_keys_and_kind():
    for key, val in [("nope", "x"), ("watch.a.nope", "x"), ("watch.a.kind", "rss")]:
        with pytest.raises(ValueError):
            config.set_value(key, val)


def test_public_watches_hide_chat_id():
    config.set_value("chat_id", "98765")
    config.set_value("watch.a.url", "https://example.com")
    out = config.public_watches(config.load())
    assert "98765" not in repr(out) and out[0]["slug"] == "a"


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "-0.5", "abc"])
def test_numeric_keys_reject_bad_numbers(bad):
    with pytest.raises(ValueError):
        config.set_value("day_cap_usd", bad)
    assert config.load().day_cap_usd == 0.10
