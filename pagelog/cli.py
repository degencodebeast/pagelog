"""The shared `pagelog` command router. Every subcommand is registered here.

A subcommand calls its module only through `pagelog.core.interfaces`. When the
module is not built yet, the command says so and exits with 2.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pagelog.core import interfaces as I

try:
    from pagelog.core.rules import VERSION as RULES_VERSION
except ImportError:  # replaced by core/rules.py when ticket 05a is merged
    RULES_VERSION = "pagelog-rules-unknown"


def _run(name: str, fn: Callable[..., Any], *args: Any) -> int:
    try:
        result = fn(*args)
    except NotImplementedError:
        print(f"pagelog {name}: not built yet", file=sys.stderr)
        return 2
    if result is not None:
        print(json.dumps(result, default=str))
    return 0


def _check(args: argparse.Namespace) -> int:
    from pagelog import check
    sys.argv = ["pagelog", args.command, *args.rest]
    check.main()
    return 0


def _config_set(args: argparse.Namespace) -> int:
    from pagelog.core import config
    try:
        config.set_value(args.key, args.value)
    except ValueError as e:
        print(f"pagelog config set: {e}", file=sys.stderr)
        return 1
    return 0


def _secrets_set(args: argparse.Namespace) -> int:
    from pagelog.core import secrets
    try:
        lines = [x.strip() for x in sys.stdin.read().splitlines() if x.strip()]
        if len(lines) != 1:
            raise ValueError("expected one line")
        secrets.set_hash(args.name, lines[0])
    except ValueError as e:
        print(f"pagelog secrets set: {e}", file=sys.stderr)
        return 1
    return 0


def _summary(args: argparse.Namespace) -> int:
    day = args.day or I.clock_now().astimezone(ZoneInfo("Africa/Lagos")).date().isoformat()
    return _run("summary", I.alert_daily_summary, day)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pagelog", description="Watch pages and packages; keep receipts.")
    p.add_argument("--version", action="version", version=RULES_VERSION)
    sub = p.add_subparsers(dest="command", metavar="command")

    s = sub.add_parser("check", help="run one check: pagelog check <slug> <url>")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(func=_check)

    s = sub.add_parser("budget", help="spend so far against the full-loop budget")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(func=_check)

    s = sub.add_parser("watch", help="run the check job, or list watches")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(func=lambda a: _run("watch", I.watch_check))

    s = sub.add_parser("summary", help="send the daily summary")
    s.add_argument("--day", help="YYYY-MM-DD (default: today)")
    s.set_defaults(func=_summary)

    s = sub.add_parser("approve", help="open the pin PR for an approved card")
    s.add_argument("--card", required=True, dest="card_id")
    s.set_defaults(func=lambda a: _run("approve", I.release_open_pr, a.card_id))

    s = sub.add_parser("verify", help="re-check a receipt from a URL")
    s.add_argument("url")
    s.set_defaults(func=lambda a: _run("verify", I.verify_from_url, a.url))

    s = sub.add_parser("scan", help="scan for keys and logins")
    s.set_defaults(func=lambda a: _run("scan", I.scan_run))

    s = sub.add_parser("breach-check", help="run the assumed-breach check")
    s.set_defaults(func=lambda a: _run("breach-check", I.release_breach_check))

    s = sub.add_parser("config", help="change the private config")
    cs = s.add_subparsers(dest="config_command", metavar="action", required=True)
    c = cs.add_parser("set", help="config set <key> <value>")
    c.add_argument("key")
    c.add_argument("value")
    c.set_defaults(func=_config_set)

    s = sub.add_parser("secrets", help="store a secret's SHA-256")
    ss = s.add_subparsers(dest="secrets_command", metavar="action", required=True)
    c = ss.add_parser("set", help="secrets set <name>; 64-hex SHA-256 on stdin")
    c.add_argument("name")
    c.set_defaults(func=_secrets_set)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
