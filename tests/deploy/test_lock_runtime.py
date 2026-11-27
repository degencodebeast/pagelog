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
