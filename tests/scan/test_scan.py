import os
import re

import pytest

from pagelog import scan


def fakes() -> dict[str, str]:
    """Built at runtime so the repo never holds a key-shaped string."""
    a = "A1b2C3d4E5f6G7h8I9j0"
    return {
        "sk-": "s" + "k-" + a * 2,
        "ghp_": "gh" + "p_" + ("Zy9Xw8Vu7" * 4),
        "github_pat_": "github" + "_pat_" + a + "_Qq11",
        "telegram bot token": "1234567" + "890:" + "AAH" + "x" * 16 + "Y" * 16,
        "Bearer": "Bear" + "er " + a + "xyz",
        "Box token": "box_dev" + "eloper_token = " + "q" * 16 + "R" * 16,
    }


@pytest.fixture
def roots(tmp_path, monkeypatch):
    home = tmp_path / "home"
    pl = tmp_path / "pagelog"
    home.mkdir()
    pl.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PAGELOG_HOME", str(pl))
    return home, pl


def slices(value: str):
    return {value[i:i + 8] for i in range(len(value) - 7)}


def test_clean_folder(roots, capsys):
    home, pl = roots
    (pl / "note.txt").write_text("Bearer of good news, a task-list, ask me, sk-1 short, ghp_ nope")
    r = scan.run()
    assert r.found is False and r.patterns == []
    assert scan.main() == 0
    assert "no known key pattern found" in capsys.readouterr().out


@pytest.mark.parametrize("name", list(fakes()))
def test_each_pattern_counted_once(roots, name):
    _, pl = roots
    (pl / "a.txt").write_text("x\n" + fakes()[name] + "\n")
    r = scan.run()
    assert r.counts[name] == 1
    assert r.patterns == [name] and r.found


def test_no_value_leaks(roots, capsys, caplog):
    home, pl = roots
    allv = fakes()
    (pl / "a.txt").write_text("\n".join(allv.values()))
    (home / ".npmrc").write_text("//registry/:_authToken=" + allv["ghp_"] + "\n")
    caplog.set_level("DEBUG")
    r = scan.run()
    scan.main()
    out = capsys.readouterr()
    blob = repr(r) + out.out + out.err + caplog.text
    for v in allv.values():
        for s in slices(v[14:]):  # skip the public prefix; pattern names are printed
            assert s not in blob
    assert r.counts["ghp_"] == 2
    assert r.counts["login:npmrc"] == 1


def test_login_presence(roots):
    home, _ = roots
    (home / ".claude").mkdir()
    (home / ".claude" / "x.json").write_text("{}")
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text("a: b")
    (home / ".netrc").write_text("machine x")
    c = scan.run().counts
    assert (c["login:claude_json"], c["login:gh_config"], c["login:netrc"], c["login:npmrc"]) == (1, 1, 1, 0)


def test_symlink_out_of_root_not_followed(roots, tmp_path):
    _, pl = roots
    outside = tmp_path / "outside.txt"
    outside.write_text(fakes()["ghp_"])
    os.symlink(outside, pl / "link.txt")
    os.symlink(tmp_path, pl / "dirlink")
    r = scan.run()
    assert r.counts["ghp_"] == 0
    assert r.counts["skipped_symlink"] == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_unreadable_counted(roots):
    _, pl = roots
    f = pl / "secret.txt"
    f.write_text(fakes()["sk-"])
    f.chmod(0)
    try:
        r = scan.run()
    finally:
        f.chmod(0o600)
    assert r.counts["skipped_unreadable"] == 1 and r.counts["sk-"] == 0


def test_binary_and_large_skipped(roots):
    _, pl = roots
    (pl / "b.bin").write_bytes(b"\0\1\2" + fakes()["sk-"].encode())
    (pl / "big.txt").write_text("x" * (scan.MAX_BYTES + 1))
    c = scan.run().counts
    assert c["skipped_binary"] == 1 and c["skipped_large"] == 1 and c["sk-"] == 0

