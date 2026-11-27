"""Each CLI form reaches the right interfaces function with the right arguments."""
import pytest

from pagelog import cli
from pagelog.core import interfaces as I


@pytest.fixture
def seen(monkeypatch):
    calls = []
    for name in ("watch_check", "watch_add", "watch_list", "watch_remove",
                 "receipt_load"):
        monkeypatch.setattr(cli.I, name, lambda *a, _n=name: calls.append((_n, a)))
    monkeypatch.setattr(cli.I, "rules_version", lambda: "rv")
    return calls


def test_check_all(seen):
    assert cli.main(["check", "--all"]) == 0
    assert seen == [("watch_check", (None, None))]


def test_check_watch_replay(seen):
    assert cli.main(["check", "--watch", "w1", "--replay", "f.json"]) == 0
    assert seen == [("watch_check", ("w1", "f.json"))]


@pytest.mark.parametrize("argv", [["check"], ["check", "--replay", "f"], ["check", "--all", "--watch", "a"]])
def test_check_bad_forms(argv, seen, capsys):
    assert cli.main(argv) == 1
    assert seen == []


def test_watch_add_builds_config(seen):
    assert cli.main(["watch", "add", "demo", "--url", "https://e.com", "--render-wait-ms", "500",
                     "--section-start", "A"]) == 0
    (name, (w,)), = seen
    assert name == "watch_add"
    assert w == I.WatchConfig(slug="demo", url="https://e.com", render_wait_ms=500, section_start="A")


def test_watch_list_and_remove(seen):
    cli.main(["watch", "list"])
    cli.main(["watch", "remove", "demo"])
    assert seen == [("watch_list", ()), ("watch_remove", ("demo",))]


def test_verify_passes_argv_to_module_main(monkeypatch):
    got = []
    monkeypatch.setattr(cli.I, "resolve", lambda m, n: (lambda argv: got.append(argv) or 1)
                        if (m, n) == ("pagelog.verify", "main") else None)
    assert cli.main(["verify", "--files", "c", "p", "r"]) == 1
    assert cli.main(["verify", "--from", "https://e.com/r"]) == 1
    assert got == [["--files", "c", "p", "r"], ["--from", "https://e.com/r"]]


def test_verify_not_built(monkeypatch, capsys):
    monkeypatch.setattr(cli.I, "resolve", lambda m, n: None)
    assert cli.main(["verify", "--from", "x"]) == 2
    assert "not built yet" in capsys.readouterr().err


def test_help_lists_actions(capsys):
    for argv, words in ((["watch", "--help"], ("add", "list", "remove")),
                        (["verify", "--help"], ("--files", "--from")),
                        (["check", "--help"], ("--all", "--watch", "--replay"))):
        with pytest.raises(SystemExit):
            cli.main(argv)
        out = capsys.readouterr().out
        assert all(w in out for w in words)


def test_skeleton_check_form_still_routes(monkeypatch):
    from pagelog import check
    import sys
    seen = {}
    monkeypatch.setattr(check, "main", lambda: seen.setdefault("argv", list(sys.argv)))
    assert cli.main(["check", "s", "https://e.com"]) == 0
    assert seen["argv"][1:] == ["check", "s", "https://e.com"]


def test_config_set_stdin_sets_value_and_prints_nothing(tmp_path, monkeypatch, capsys):
    import io
    from pagelog.core import config
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO("123456789\n"))
    assert cli.main(["config", "set", "chat_id", "--stdin"]) == 0
    assert config.load().chat_id == "123456789"
    out = capsys.readouterr()
    assert "123456789" not in out.out + out.err


@pytest.mark.parametrize("stdin,extra", [("\n", []), ("", []), ("x\n", ["val"])])
def test_config_set_stdin_refusals(stdin, extra, tmp_path, monkeypatch, capsys):
    import io
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    assert cli.main(["config", "set", "chat_id", *extra, "--stdin"]) == 1


def test_scan_routes_to_scan_main(monkeypatch):
    monkeypatch.setattr(cli.I, "resolve", lambda m, n: (lambda: 0) if (m, n) == ("pagelog.scan", "main") else None)
    assert cli.main(["scan"]) == 0
    monkeypatch.setattr(cli.I, "resolve", lambda m, n: (lambda: 3))
    assert cli.main(["scan"]) == 3


def test_scan_not_built(monkeypatch, capsys):
    monkeypatch.setattr(cli.I, "resolve", lambda m, n: None)
    assert cli.main(["scan"]) == 2
    assert "not built yet" in capsys.readouterr().err


@pytest.mark.parametrize("exc", [ValueError("bad slug"), FileNotFoundError("no such file"),
                                 __import__("json").JSONDecodeError("bad json", "x", 0)])
def test_module_errors_print_no_traceback(exc, monkeypatch, capsys):
    def boom(*a):
        raise exc
    monkeypatch.setattr(cli.I, "watch_remove", boom)
    assert cli.main(["watch", "remove", "nope"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("pagelog watch remove: ") and "Traceback" not in err


def test_config_set_stdin_blank_refused(tmp_path, monkeypatch):
    import io
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO("   \n"))
    assert cli.main(["config", "set", "chat_id", "--stdin"]) == 1


def test_config_set_stdin_bad_number_hides_value(tmp_path, monkeypatch, capsys):
    import io
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO("secretabc\n"))
    assert cli.main(["config", "set", "day_cap_usd", "--stdin"]) == 1
    err = capsys.readouterr().err
    assert "secretabc" not in err and "not valid for day_cap_usd" in err
