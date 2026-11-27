"""Free checks that deploy.sh and set-dns-policy.sh run on the Sprite with
`uv run --no-sync python deploy/remote_checks.py <check>`.

Prints providers, counts, slugs and yes/no only: never a connection id, URL or the chat id.
Exit 0 pass, 1 fail, 3 "not built yet".
"""
from __future__ import annotations

import argparse
import contextlib
import io
import sys


def gateway() -> int:
    from pagelog.core import gateway
    try:
        providers = sorted(gateway.urls())  # exactly one connection per provider, else Unknown
    except Exception as e:  # Unknown or Refused: report, never retry
        print(f"gateway/list: FAIL ({type(e).__name__}: {e}); no retry")
        return 1
    for p in providers:
        print(f"  {p}: 1 connection")
    print(f"gateway/list: PASS ({len(providers)} providers, exactly one connection each)")
    return 0


DENIED_HOST = "example.com"  # outside deploy/dns-policy.json


def _resolver_code(e: BaseException | None) -> str:
    import socket
    while e is not None:
        if isinstance(e, socket.gaierror):
            return str(e.args[0])
        e = e.__cause__ or e.__context__
    return "none"


def dns() -> int:
    """A host outside the DNS allowlist must give Refused with layer `dns` (ticket 18).

    Prints the resolver error code too, so the live run shows which code the policy gives."""
    from pagelog.core import direct
    from pagelog.core.interfaces import Refused
    try:
        direct.call(DENIED_HOST, "GET", "/", timeout=10)
    except Refused as e:
        ok = e.refusal.layer == "dns"
        print(f"dns: {'PASS' if ok else 'FAIL'} ({DENIED_HOST}: layer {e.refusal.layer}; "
              f"resolver code {_resolver_code(e)})")
        return 0 if ok else 1
    except Exception as e:  # Unknown: report, never retry
        print(f"dns: FAIL ({DENIED_HOST}: {type(e).__name__}, not layer dns; "
              f"resolver code {_resolver_code(e)}); no retry")
        return 1
    print(f"dns: FAIL ({DENIED_HOST} answered; the policy does not deny it)")
    return 1


def network_json() -> int:
    """The Sprite's read-only /.sprite/policy/network.json holds the rules of deploy/dns-policy.json."""
    import json
    from pathlib import Path
    want = json.loads((Path(__file__).parent / "dns-policy.json").read_text())["rules"]
    try:
        got = json.loads(Path("/.sprite/policy/network.json").read_text())["rules"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"network.json: FAIL ({type(e).__name__}); no retry")
        return 1
    if got != want:
        print(f"network.json: FAIL (rules differ: {json.dumps(got)})")
        return 1
    print(f"network.json: PASS ({len(got)} rules, as in deploy/dns-policy.json)")
    return 0


def config() -> int:
    from pagelog.core import config
    c = config.load()
    print(f"config.toml loads: {len(c.watches)} watches; chat id set: {'yes' if c.chat_id else 'no'}")
    for w in c.watches:
        print(f"  {w.slug} ({w.kind})")
    return 0 if c.watches and c.chat_id else 1


def watch_list() -> int:
    """Run `pagelog watch list` only when the router has that subcommand.

    Until it does, `pagelog watch` starts the check job (paid), so it is not called."""
    from pagelog import cli
    from pagelog.core import config

    def subcommands(p: argparse.ArgumentParser) -> dict:
        for a in p._actions:
            if isinstance(a, argparse._SubParsersAction):
                return a.choices
        return {}

    watch = subcommands(cli.build_parser()).get("watch")
    if watch is None or "list" not in subcommands(watch):
        print("pagelog watch list: not built yet (the router has no `watch list`; see Q-07-1)")
        return 3
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = cli.main(["watch", "list"])
    chat_id = config.load().chat_id
    if chat_id and chat_id in out.getvalue():
        print("pagelog watch list: FAIL (output holds the chat id; not printed)")
        return 1
    print(out.getvalue(), end="")
    return rc


if __name__ == "__main__":
    checks = {"gateway": gateway, "dns": dns, "network-json": network_json, "config": config, "watch-list": watch_list}
    if len(sys.argv) != 2 or sys.argv[1] not in checks:
        sys.exit(f"usage: remote_checks.py {'|'.join(checks)}")
    sys.exit(checks[sys.argv[1]]())
