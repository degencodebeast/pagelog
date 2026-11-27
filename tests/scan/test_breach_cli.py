"""`pagelog breach-check` on the fake transport writes a breach receipt."""
import json

from test_breach import world  # noqa: F401
from pagelog import cli


def test_breach_check_command_writes_a_breach_receipt(world, capsys, monkeypatch):
    monkeypatch.setattr(cli.I, "scan_policy_exit", lambda: 1)  # the Sprite policy file is not here
    assert cli.main(["breach-check"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["kind"] == "breach" and r["verdict"] == "NO CHANGE"
    assert "DNS step not run: policy not on" in r["rule"]
