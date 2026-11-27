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
    for k in list(os.environ):  # the real environment may hold real keys
        monkeypatch.delenv(k)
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
    assert r.counts["skipped_symlink"] == 2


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



def test_fifo_is_skipped_not_read(roots):
    _, pl = roots
    os.mkfifo(pl / "pipe")
    (pl / "ok.txt").write_text("hello")
    r = scan.run()  # would hang if the FIFO were opened
    assert r.counts["skipped_special"] == 1 and r.counts["files_scanned"] == 1


def test_env_values_scanned_never_printed(roots, monkeypatch, capsys):
    v = fakes()["ghp_"]
    monkeypatch.setenv("SOME_VAR", v)
    r = scan.run()
    scan.main()
    out = capsys.readouterr()
    assert r.counts["ghp_"] == 1 and r.counts["env_vars_matched"] == 1
    assert "SOME_VAR" not in repr(r)
    for sl in slices(v[14:]):
        assert sl not in repr(r) + out.out + out.err


def test_shell_rc_and_git_credentials_scanned(roots):
    home, _ = roots
    (home / ".bashrc").write_text("export X=" + fakes()["ghp_"] + "\n")
    (home / ".git-credentials").write_text("https://u:" + fakes()["github_pat_"] + "@github.com\n")
    r = scan.run()
    assert r.counts["ghp_"] == 1 and r.counts["github_pat_"] == 1
    assert r.counts["login:bashrc"] == 1 and r.counts["login:git_credentials"] == 1


def test_headline_nothing_scanned(roots, capsys):
    scan.main()
    assert capsys.readouterr().out.startswith("nothing scanned")


def test_headline_counts_skips(roots, capsys):
    _, pl = roots
    (pl / "a.txt").write_text("hi")
    (pl / "big.txt").write_text("x" * (scan.MAX_BYTES + 1))
    scan.main()
    out = capsys.readouterr().out
    assert "no known key pattern found in 1 files; 1 skipped" in out
    assert "1 files in the Pagelog home and 0 of 8 login paths" in out
    assert "no key" not in out.replace("no known key", "")


def test_dedupe_by_inode(roots):
    _, pl = roots
    (pl / "a.txt").write_text(fakes()["ghp_"])
    os.link(pl / "a.txt", pl / "b.txt")
    assert scan.run().counts["ghp_"] == 1


def test_false_positives_not_matched(roots):
    _, pl = roots
    (pl / "a.txt").write_text(
        "Authorization: Bear" "er /usr/local/share/some/long/path\n"
        "s" "k-hynix-memory-chip-supply-news\n"
        "build 1234567890:" + "a" * 35 + "\n"
        "bear" "er tokenwithnodigitsatall\n"
    )
    assert scan.run().found is False


def test_real_forms_still_match(roots):
    _, pl = roots
    (pl / "a.txt").write_text(
        "authorization: bear" + "er " + "ab12" * 6 + "\n"
        'TOKEN="1234567890:' + "a" * 35 + '"\n'
        "https://api.telegram.org/bot1234567890:" + "b" * 35 + "/getMe\n"
        "s" + "k-proj-" + "Ab1" * 10 + "\n"
    )
    c = scan.run().counts
    assert c["Bearer"] == 1 and c["telegram bot token"] == 2 and c["sk-"] == 1
