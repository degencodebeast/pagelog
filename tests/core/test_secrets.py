import hashlib

import pytest

from pagelog.core import secrets


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    return tmp_path


def test_check(home):
    secrets.set_hash("cron", hashlib.sha256(b"s3cret").hexdigest())
    assert secrets.check("cron", "s3cret")
    assert not secrets.check("cron", "other")
    assert not secrets.check("cron", "")
    assert not secrets.check("unknown", "s3cret")
    assert (home / "secrets.toml").stat().st_mode & 0o777 == 0o600


def test_set_rejects_non_hash():
    for bad in ["s3cret", "ab" * 31, "zz" * 32, "", "ab" * 33]:
        with pytest.raises(ValueError):
            secrets.set_hash("cron", bad)
    with pytest.raises(ValueError):
        secrets.set_hash("Bad Name", "ab" * 32)


def test_uppercase_hash_is_accepted_and_lowered():
    secrets.set_hash("t", hashlib.sha256(b"x").hexdigest().upper())
    assert secrets.check("t", "x")


def test_two_names_kept():
    secrets.set_hash("a", hashlib.sha256(b"1").hexdigest())
    secrets.set_hash("b", hashlib.sha256(b"2").hexdigest())
    assert secrets.check("a", "1") and secrets.check("b", "2")
