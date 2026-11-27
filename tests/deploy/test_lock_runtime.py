"""The redeploy lock check: only a runtime (non-dev) change in uv.lock stops an offline redeploy."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
spec = importlib.util.spec_from_file_location("lock_runtime", ROOT / "deploy" / "lock_runtime.py")
lr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lr)

LOCK = (ROOT / "uv.lock").read_text()
POLICY = (ROOT / "deploy" / "dns-policy.json").read_text()


def bump(lock: str, name: str) -> str:
    """The same lock with package <name> at another version."""
    new, n = re.subn(rf'(name = "{name}"\nversion = ")([^"]+)"', r'\g<1>\g<2>.post9"', lock)
    assert n == 1
    return new


def test_same_lock_is_ok():
    assert lr.check(LOCK, LOCK, POLICY)[0] == 0


def test_dev_only_change_is_ok_with_the_policy_on():
    for dev in ("hypothesis", "pytest"):
        rc, msg = lr.check(bump(LOCK, dev), LOCK, POLICY)
        assert rc == 0 and msg.startswith("lock check: ok")


def test_runtime_change_stops_and_asks_for_a_policy_lift():
    for pkg in ("httpx", "starlette", "anthropic", "agno"):
        rc, msg = lr.check(bump(LOCK, pkg), LOCK, POLICY)
        assert rc == 1 and msg.startswith("lock check: STOP")
        assert "policy lift needs the builder's yes" in msg and "never lifts it" in msg


def test_runtime_change_with_no_policy_points_to_online():
    for net in (None, '{"rules": []}'):
        rc, msg = lr.check(bump(LOCK, "httpx"), LOCK, net)
        assert rc == 1 and "--online" in msg


def test_no_deployed_lock_stops():
    assert lr.check(None, LOCK, POLICY)[0] == 1


def test_policy_on():
    assert lr.policy_on(POLICY)
    assert not lr.policy_on(None) and not lr.policy_on('{"rules": []}')
    assert not lr.policy_on('{"rules": [{"include": "defaults"}]}')  # the preset alone allows PyPI
    assert lr.policy_on('{"rules": [{"include": "defaults"}, {"action": "deny", "domain": "*"}]}')


# --- S1: an unreadable policy state is unknown, never "off" -------------------------------------

import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

import pytest  # noqa: E402

BAD_POLICIES = {"bad-json": "{bad", "list": "[]", "empty": "", "rules-not-list": '{"rules": 3}',
                "rule-not-object": '{"rules": ["x"]}'}


@pytest.mark.parametrize("text", list(BAD_POLICIES.values()), ids=list(BAD_POLICIES))
def test_bad_policy_is_unknown_and_stops_even_with_the_same_lock(text):
    assert lr.policy_state(text) == "unknown"
    rc, msg = lr.check(LOCK, LOCK, text)
    assert rc == 1 and "policy state unknown" in msg


def test_policy_states():
    assert lr.policy_state(None) == "off" and lr.policy_state('{"rules": []}') == "off"
    assert lr.policy_state(POLICY) == "on"


@pytest.mark.parametrize("text,code", [(POLICY, 0), ('{"rules": []}', 1), ("{bad", 2), ("[]", 2), ("", 2)])
def test_policy_on_cli_has_three_results(tmp_path, text, code):
    f = tmp_path / "network.json"
    f.write_text(text)
    r = subprocess.run([sys.executable, "-I", str(ROOT / "deploy" / "lock_runtime.py"), "policy-on", str(f)])
    assert r.returncode == code


FAKE_SPRITE = r'''#!/usr/bin/env python3
"""Stand-in for `sprite exec ... -- bash -lc CMD`: answers the redeploy fetches, runs nothing."""
import base64, os, re, sys
args = sys.argv[1:]
cmd = args[args.index("--") + 1:][-1]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(cmd + "\n")
m = re.match(r"if \[ -r (\S+) \]", cmd)
if not m:
    sys.exit(0)
path = m.group(1)
if path.endswith("network.json") and os.environ.get("FAKE_NO_MARKERS"):
    print("bash: warning: some login noise")
    sys.exit(0)
src = os.environ.get("FAKE_POLICY", "") if path.endswith("network.json") else os.environ["FAKE_LOCK"]
assert path.endswith(".installed-uv.lock") or path.endswith("network.json"), path
if src and os.path.exists(src):
    print("BEGIN"); print(base64.b64encode(open(src, "rb").read()).decode()); print("END")
else:
    print("ABSENT")
'''


@pytest.mark.skipif(not shutil.which("bash") or not shutil.which("git"), reason="needs bash and git")
@pytest.mark.parametrize("online", [False, True], ids=["offline", "online"])
@pytest.mark.parametrize("case", ["bad-json", "list", "empty", "no-markers"])
def test_redeploy_stops_on_unknown_policy_with_no_sync(tmp_path, case, online):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "sprite"
    fake.write_text(FAKE_SPRITE)
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "FAKE_LOG": str(tmp_path / "log"), "FAKE_LOCK": str(ROOT / "uv.lock")}
    env.pop("SPRITE_ORG", None)
    if case == "no-markers":
        env["FAKE_NO_MARKERS"] = "1"
    else:
        (tmp_path / "network.json").write_text(BAD_POLICIES[case])
        env["FAKE_POLICY"] = str(tmp_path / "network.json")
    r = subprocess.run(["bash", str(ROOT / "deploy" / "redeploy.sh"), "--live", "--sprite", "hack-pagelog",
                        *(["--online"] if online else [])],
                       capture_output=True, text=True, env=env, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 1
    stop = [line for line in r.stderr.splitlines() if line.startswith("STOP:")]
    assert len(stop) == 1 and len(stop[0]) > len("STOP: ") + 10  # N1: a reason, never a bare STOP
    assert "unknown" in stop[0]
    sent = (tmp_path / "log").read_text()
    assert "uv sync" not in sent and "mkdir" not in sent  # zero sync of code or packages
