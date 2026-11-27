"""The DNS allowlist file and the `dns` Sprite check behind deploy/set-dns-policy.sh."""
import importlib.util
import json
import socket
from pathlib import Path

import httpx

from pagelog.core import gateway

DEPLOY = Path(__file__).parent.parent.parent / "deploy"
spec = importlib.util.spec_from_file_location("remote_checks", DEPLOY / "remote_checks.py")
remote_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote_checks)


def test_policy_allows_three_hosts_and_denies_the_rest():
    rules = json.loads((DEPLOY / "dns-policy.json").read_text())["rules"]
    assert rules == [
        {"action": "allow", "domain": "api.sprites.dev"},
        {"action": "allow", "domain": "api.osv.dev"},
        {"action": "allow", "domain": "registry.npmjs.org"},
        {"action": "deny", "domain": "*"},
    ]  # no `include: defaults`: that preset allows GitHub, npm, PyPI and more


def lookup_fails(monkeypatch, code):
    def h(req):
        try:
            raise socket.gaierror(code, "x")
        except socket.gaierror as e:
            raise httpx.ConnectError("dns") from e
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(h))


def test_dns_check_passes_on_name_not_found_and_prints_the_code(monkeypatch, capsys):
    lookup_fails(monkeypatch, -2)
    assert remote_checks.dns() == 0
    assert capsys.readouterr().out.startswith("dns: PASS (example.com: layer dns; resolver code -2)")


def test_dns_check_fails_and_shows_the_code_when_not_layer_dns(monkeypatch, capsys):
    code = socket.EAI_AGAIN  # Unknown in core.direct today (Q-05a-6)
    lookup_fails(monkeypatch, code)
    assert remote_checks.dns() == 1
    out = capsys.readouterr().out
    assert "dns: PASS" not in out and f"resolver code {code}" in out


def test_dns_check_fails_when_the_host_answers(monkeypatch, capsys):
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    assert remote_checks.dns() == 1
    assert "does not deny it" in capsys.readouterr().out


def test_dry_run_proves_the_sprite_before_the_post():
    """N4: the remote_checks.py usage check and a gateway check come before the POST."""
    import subprocess
    r = subprocess.run(["bash", str(DEPLOY / "set-dns-policy.sh"), "--dry-run", "--sprite", "hack-pagelog"],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    post = out.index("  POST https://api.sprites.dev/v1/sprites/<SPRITE_NAME>/policy/network")
    assert out.index(r"remote_checks.py\ usage") < post
    assert out.index(r"remote_checks.py\ gateway") < post
    assert out.rindex(r"remote_checks.py\ gateway") > post  # and again after the policy is on
