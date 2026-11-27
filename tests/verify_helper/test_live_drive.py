"""The verify helper's page-loop live drive: command building, receipt reading, masking.
A fake runner stands in for the Sprite. No network, no process is started."""
import importlib.util
import json
import shlex
import subprocess
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "verify_helper", Path(__file__).resolve().parents[2] / ".claude/skills/verify/verify.py")
V = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V)

CD_PREFIX = ["sprite", "exec", "-s", "hack-pagelog", "--", "bash", "-lc",
             'cd /home/sprite/pagelog-src && .venv/bin/pagelog "$@"', "_"]


class FakeRun:
    def __init__(self, stdout="", stderr=""):
        self.calls, self.out = [], (stdout, stderr)

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, *self.out)


def test_command_is_prefix_plus_check_watch_slug():
    assert V.live_cmd([".venv/bin/pagelog"], "azure") == [".venv/bin/pagelog", "check", "--watch", "azure"]


def test_cd_form_args_land_after_underscore():
    cmd = V.live_cmd(CD_PREFIX, "azure")
    assert cmd[:len(CD_PREFIX)] == CD_PREFIX
    assert cmd[cmd.index("_") + 1:] == ["check", "--watch", "azure"]


def test_uv_no_sync_prefix():
    p = ["sprite", "exec", "-s", "s", "--", "uv", "run", "--no-sync", "pagelog"]
    assert V.live_cmd(p, "x") == p + ["check", "--watch", "x"]


def test_live_check_passes_exact_list_to_runner_and_never_old_route():
    run = FakeRun("[]")
    V.live_check(CD_PREFIX, "azure", run=run)
    (cmd, kw), = run.calls
    assert cmd == CD_PREFIX + ["check", "--watch", "azure"]
    assert kw == {"capture_output": True, "text": True}
    assert "page-loop" not in cmd[len(CD_PREFIX):]


def test_last_receipt_of_the_slug():
    out = json.dumps([
        {"watch": "other", "verdict": "ALERT", "id": "other/1"},
        {"watch": "azure", "verdict": "NO CHANGE", "id": "azure/1"},
        {"watch": "azure", "verdict": "ALERT", "id": "azure/2",
         "alert": {"message_id": 7}, "cost": {"total": 0.03}},
    ])
    r = V.last_receipt(out, "azure")
    assert (r["id"], r["verdict"], r["alert"]["message_id"], r["cost"]["total"]) == ("azure/2", "ALERT", 7, 0.03)


@pytest.mark.parametrize("bad", ["", "not json", "{}", "[]", json.dumps([{"watch": "other"}])])
def test_last_receipt_missing_is_empty(bad):
    assert V.last_receipt(bad, "azure") == {}


def test_mask_gateway_chat_and_cron_key(monkeypatch):
    monkeypatch.setenv("PAGELOG_CRON_KEY", "s3cret-key")
    text = ('GET /v1/gateway/box/abc123_-x {"chat_id": -100123} {"chat_id": "42"} '
            "X-Pagelog-Cron: s3cret-key and again s3cret-key")
    out = V.mask(text)
    for leak in ("abc123_-x", "-100123", '"42"', "s3cret-key"):
        assert leak not in out
    assert "X-Pagelog-Cron: <masked>" in out


def test_mask_without_env_key_still_masks_header(monkeypatch):
    monkeypatch.delenv("PAGELOG_CRON_KEY", raising=False)
    assert "abc" not in V.mask("x-pagelog-cron: abc")


def test_dry_output_shows_the_command(capsys):
    run = FakeRun("[]")
    V.live_check(CD_PREFIX, "azure", run=run)
    line = "DRY: " + shlex.join(run.calls[0][0])
    with capsys.disabled():
        print(line)
    # quoted, so a pasted line keeps `&&` inside the bash -lc string
    assert "'cd /home/sprite/pagelog-src && .venv/bin/pagelog \"$@\"' _ check --watch azure" in line


def test_mask_header_stops_at_a_quote_and_the_json_still_parses(monkeypatch):
    monkeypatch.delenv("PAGELOG_CRON_KEY", raising=False)
    text = json.dumps([{"watch": "azure", "verdict": "ALERT", "note": "X-Pagelog-Cron: abc"}])
    out = V.mask(text)
    assert "abc" not in out and "X-Pagelog-Cron: <masked>" in out
    assert json.loads(out)[0]["verdict"] == "ALERT"
    assert V.last_receipt(out, "azure")["verdict"] == "ALERT"
