"""The shared uv sync step: redeploy installs offline, the first deploy does not (Q-11-7)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).parent.parent.parent / "deploy"
pytestmark = pytest.mark.skipif(not shutil.which("bash") or not shutil.which("git"), reason="needs bash and git")


def dry_run(script: str, *args: str) -> str:
    r = subprocess.run(["bash", str(DEPLOY / script), "--dry-run", "--sprite", "hack-pagelog", *args],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return r.stdout


def sync_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if re.search(r"uv\\ sync", line)]


def test_redeploy_syncs_offline():
    lines = sync_lines(dry_run("redeploy.sh"))
    assert len(lines) == 1 and lines[0].endswith(r"uv\ sync\ --frozen\ --no-dev\ --offline")


def test_redeploy_online_syncs_with_network():
    lines = sync_lines(dry_run("redeploy.sh", "--online"))
    assert len(lines) == 1 and lines[0].endswith(r"uv\ sync\ --frozen\ --no-dev")


def test_first_deploy_syncs_with_network(tmp_path):
    chat = tmp_path / "chat"
    chat.write_text("1")
    out = dry_run("deploy.sh", "--chat-id-file", str(chat))
    lines = sync_lines(out)
    assert len(lines) == 1 and lines[0].endswith(r"uv\ sync\ --frozen\ --no-dev")
    assert "--offline" not in lines[0]


@pytest.mark.parametrize("script", ["deploy.sh", "redeploy.sh", "set-dns-policy.sh"])
def test_sprite_steps_never_sync_the_dev_group(script, tmp_path):
    chat = tmp_path / "chat"
    chat.write_text("1")
    out = dry_run(script, *(["--chat-id-file", str(chat)] if script == "deploy.sh" else []))
    runs = [line for line in out.splitlines() if r"uv\ run" in line]
    assert all(r"uv\ run\ --no-sync" in line for line in runs)
    assert not re.search(r"uv\\ run\\ --locked|uv\\ sync\\ --locked", out)
