import hashlib
import io

import pytest

from pagelog import cli
from pagelog.core import config, secrets

SUBS = ["check", "watch", "summary", "approve", "verify", "scan", "breach-check", "config", "secrets"]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))


def test_help_lists_every_subcommand(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for s in SUBS:
        assert s in out


def test_version_prints_rules_label(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert capsys.readouterr().out.strip() == cli.RULES_VERSION


@pytest.mark.parametrize("argv", [["scan"], ["breach-check"], ["approve", "--card", "abc"], ["verify", "--from", "http://x"], ["check", "--all"], ["watch", "list"]])
def test_unbuilt_stub_says_so(argv, capsys, monkeypatch):
    def missing(*a, **k):
        raise NotImplementedError("x")
    for name in ("scan_run", "scan_policy_exit", "scan_breach_check", "release_open_pr", "watch_check", "watch_list"):
        monkeypatch.setattr(cli.I, name, missing)
    monkeypatch.setattr(cli.I, "resolve", lambda module, name: None)
    assert cli.main(argv) == 2
    assert "not built yet" in capsys.readouterr().err


def test_check_routes_to_existing_main(monkeypatch):
    import sys
    from pagelog import check
    seen = {}
    monkeypatch.setattr(check, "main", lambda: seen.setdefault("argv", list(sys.argv)))
    assert cli.main(["check", "slug", "https://example.com"]) == 0
    assert seen["argv"][1:] == ["check", "slug", "https://example.com"]


def test_config_set(capsys):
    assert cli.main(["config", "set", "video_url", "https://example.com/v"]) == 0
    assert config.load().video_url == "https://example.com/v"
    assert cli.main(["config", "set", "bogus", "x"]) == 1


def test_secrets_set_stdin(monkeypatch, capsys):
    good = hashlib.sha256(b"k").hexdigest()
    monkeypatch.setattr("sys.stdin", io.StringIO(good + "\n"))
    assert cli.main(["secrets", "set", "cron"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert secrets.check("cron", "k")


def test_secrets_set_rejects_plain_secret(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("my-plain-secret\n"))
    assert cli.main(["secrets", "set", "cron"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "my-plain-secret" not in captured.err
    assert not secrets.check("cron", "my-plain-secret")


def test_budget_routes_to_existing_main(monkeypatch):
    import sys
    from pagelog import check
    seen = {}
    monkeypatch.setattr(check, "main", lambda: seen.setdefault("argv", list(sys.argv)))
    assert cli.main(["budget"]) == 0
    assert seen["argv"][1:] == ["budget"]


def test_approve_needs_card_flag(capsys):
    with pytest.raises(SystemExit):
        cli.main(["approve", "abc"])
    assert "--card" in capsys.readouterr().err


def test_summary_default_day_is_lagos(monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setattr(cli.I, "clock_now", lambda: datetime(2026, 11, 27, 23, 30, tzinfo=timezone.utc))
    seen = []
    monkeypatch.setattr(cli.I, "alert_daily_summary", lambda d: seen.append(d))
    assert cli.main(["summary"]) == 0
    assert seen == ["2026-11-28"]


def test_secrets_set_rejects_extra_lines(monkeypatch):
    good = hashlib.sha256(b"k").hexdigest()
    monkeypatch.setattr("sys.stdin", io.StringIO(good + "\nextra\n"))
    assert cli.main(["secrets", "set", "cron"]) == 1
    assert not secrets.check("cron", "k")


def test_breach_check_calls_both_functions_with_no_extra_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.I, "scan_policy_exit", lambda *a, **k: calls.append(("policy_exit", a, k)) or 0)
    monkeypatch.setattr(cli.I, "scan_breach_check", lambda *a, **k: calls.append(("breach_check", a, k)) or {})
    assert cli.main(["breach-check"]) == 0
    assert calls == [("policy_exit", (), {}), ("breach_check", (0,), {})]
