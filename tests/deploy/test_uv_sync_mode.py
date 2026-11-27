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
    assert len(lines) == 1 and r"uv\ sync\ --locked\ --no-dev\ --offline\;" in lines[0]


def test_redeploy_online_syncs_with_network():
    lines = sync_lines(dry_run("redeploy.sh", "--online"))
    assert len(lines) == 1 and r"uv\ sync\ --locked\ --no-dev\;" in lines[0]


def test_first_deploy_syncs_with_network(tmp_path):
    chat = tmp_path / "chat"
    chat.write_text("1")
    out = dry_run("deploy.sh", "--chat-id-file", str(chat))
    lines = sync_lines(out)
    assert len(lines) == 1 and r"uv\ sync\ --locked\ --no-dev\;" in lines[0]
    assert "--offline" not in lines[0]


def test_marker_is_written_only_after_the_sync_and_the_lock_check_reads_it():
    """N2: the marker copy comes after `uv sync` in one `set -e` command; the lock check fetches it."""
    out = dry_run("redeploy.sh")
    (line,) = sync_lines(out)
    assert line.index(r"set\ -e") < line.index(r"uv\ sync") < line.index(r"cp\ uv.lock\ /home/sprite/pagelog-src.installed-uv.lock")
    assert line.index("pagelog-src.installed-uv.lock") < line.index(r"uv\ sync:\ PASS")
    fetches = [x for x in out.splitlines() if r"-r\ /home/sprite/pagelog-src.installed-uv.lock" in x]
    assert len(fetches) == 1 and out.index(fetches[0]) < out.index(line)


def test_no_frozen_sync_is_left():
    for script in ("redeploy.sh", "set-dns-policy.sh"):
        assert "--frozen" not in dry_run(script)


@pytest.mark.parametrize("script", ["deploy.sh", "redeploy.sh", "set-dns-policy.sh"])
def test_sprite_steps_never_sync_the_dev_group(script, tmp_path):
    chat = tmp_path / "chat"
    chat.write_text("1")
    out = dry_run(script, *(["--chat-id-file", str(chat)] if script == "deploy.sh" else []))
    runs = [line for line in out.splitlines() if r"uv\ run" in line]
    assert all(r"uv\ run\ --no-sync" in line for line in runs)
    assert not re.search(r"uv\\ run\\ --locked|--frozen", out)
