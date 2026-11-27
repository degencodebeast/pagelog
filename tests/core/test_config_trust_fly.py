import pytest

from pagelog.core import config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    return tmp_path


def test_default_false():
    assert config.load().trust_fly_client_ip is False


def test_set_true_then_false():
    config.set_value("trust_fly_client_ip", "true")
    assert config.load().trust_fly_client_ip is True
    config.set_value("trust_fly_client_ip", "false")
    assert config.load().trust_fly_client_ip is False


@pytest.mark.parametrize("bad", ["True", "1", "0", "yes", "", "tru"])
def test_set_bad_value_refused_and_nothing_written(home, bad):
    with pytest.raises(ValueError, match="true or false"):
        config.set_value("trust_fly_client_ip", bad)
    assert not (home / "config.toml").exists()


@pytest.mark.parametrize("toml", ['"true"', "1", "0", '"yes"'])
def test_load_bad_toml_value_fails(home, toml):
    (home / "config.toml").write_text(f"trust_fly_client_ip = {toml}\n")
    with pytest.raises(ValueError, match="true or false"):
        config.load()


def test_load_toml_bool(home):
    (home / "config.toml").write_text("trust_fly_client_ip = true\n")
    assert config.load().trust_fly_client_ip is True
