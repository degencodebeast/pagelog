"""The shared `pagelog` command router. Every subcommand is registered here.

A subcommand calls its module only through `pagelog.core.interfaces`. When the
module is not built yet, the command says so and exits with 2.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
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
    except (ValueError, OSError) as e:  # JSONDecodeError is a ValueError
        print(f"pagelog {name}: {e}", file=sys.stderr)
        return 1
    if result is not None:
        print(json.dumps(result, default=str))
    return 0


def _check(args: argparse.Namespace) -> int:
    from pagelog import check
    sys.argv = ["pagelog", args.command, *args.rest]
    check.main()
    return 0


def _check_route(args: argparse.Namespace) -> int:
    if args.rest:  # skeleton form: check <slug> <url>
        if args.all or args.watch or args.replay:
            print("pagelog check: use <slug> <url> or --all/--watch, not both", file=sys.stderr)
            return 1
        return _check(argparse.Namespace(command="check", rest=args.rest))
    if args.all == bool(args.watch):
        print("pagelog check: give --all or --watch <id>", file=sys.stderr)
        return 1
    if args.replay and not args.watch:
        print("pagelog check: --replay needs --watch <id>", file=sys.stderr)
        return 1
    return _run("check", I.watch_check, args.watch, args.replay)


def _watch_add(args: argparse.Namespace) -> int:
    watch = I.WatchConfig(
        slug=args.slug, url=args.url, kind=args.kind, region_note=args.region_note,
        npm_package=args.npm_package, render_wait_ms=args.render_wait_ms,
        section_start=args.section_start, section_end=args.section_end)
    return _run("watch add", I.watch_add, watch)


def _release(name: str, fn: str, *args: str) -> int:
    f = I.resolve("pagelog.release.approve", fn)
    if f is None:
        print(f"pagelog {name}: not built yet", file=sys.stderr)
        return 2
    return _run(name, f, *args)


def _verify(rest: list[str]) -> int:
    main = I.resolve("pagelog.verify", "main")
    if main is None:
        print("pagelog verify: not built yet", file=sys.stderr)
        return 2
    return main(rest) or 0


def _config_set(args: argparse.Namespace) -> int:
    from pagelog.core import config
    try:
        value = args.value
        if args.stdin:
            if value is not None:
                raise ValueError("give a value or --stdin, not both")
            value = sys.stdin.readline().strip()
            if not value:
                raise ValueError("empty value on stdin")
        elif value is None:
            raise ValueError("give a value or --stdin")
        try:
            config.set_value(args.key, value)
        except ValueError as e:
            if not args.stdin:
                raise
            raise ValueError(f"value not valid for {args.key}") from None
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


def _scan(args: argparse.Namespace) -> int:
    main = I.resolve("pagelog.scan", "main")
    if main is None:
        print("pagelog scan: not built yet", file=sys.stderr)
        return 2
    return main() or 0


def _summary(args: argparse.Namespace) -> int:
    day = args.day or I.clock_now().astimezone(ZoneInfo("Africa/Lagos")).date().isoformat()
    return _run("summary", I.alert_daily_summary, day)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pagelog", description="Watch pages and packages; keep receipts.")
    p.add_argument("--version", action="version", version=RULES_VERSION)
    sub = p.add_subparsers(dest="command", metavar="command")

    s = sub.add_parser("check", help="run checks: --all, or --watch <id> [--replay <fixture>]")
    s.add_argument("--all", action="store_true", help="check every watch")
    s.add_argument("--watch", metavar="ID", help="check one watch")
    s.add_argument("--replay", metavar="FIXTURE", help="use a saved fixture, no fetch")
    s.add_argument("rest", nargs="*", help="one page check: <slug> <url>")
    s.set_defaults(func=_check_route)

    s = sub.add_parser("budget", help="spend so far against the full-loop budget")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(func=_check)

    s = sub.add_parser("watch", help="manage watches: add, list, remove")
    ws = s.add_subparsers(dest="watch_command", metavar="action", required=True)
    c = ws.add_parser("add", help="add a watch")
    c.add_argument("slug")
    c.add_argument("--url", default="")
    c.add_argument("--kind", choices=["page", "npm"], default="page")
    c.add_argument("--region-note", default="")
    c.add_argument("--npm-package", default="")
    c.add_argument("--render-wait-ms", type=int, default=0)
    c.add_argument("--section-start", default="")
    c.add_argument("--section-end", default="")
    c.set_defaults(func=_watch_add)
    c = ws.add_parser("list", help="list watches (no chat id)")
    c.set_defaults(func=lambda a: _run("watch list", I.watch_list))
    c = ws.add_parser("approve", help="mark a version as checked by you: <watch> <version>")
    c.add_argument("watch_id")
    c.add_argument("version")
    c.set_defaults(func=lambda a: _release("watch approve", "approve", a.watch_id, a.version))
    c = ws.add_parser("accept-repo", help="accept the repository the latest release names: <watch> <owner/repo>")
    c.add_argument("watch_id")
    c.add_argument("repo")
    c.set_defaults(func=lambda a: _release("watch accept-repo", "accept_repo", a.watch_id, a.repo))
    c = ws.add_parser("remove", help="remove a watch")
    c.add_argument("watch_id")
    c.set_defaults(func=lambda a: _run("watch remove", I.watch_remove, a.watch_id))

    s = sub.add_parser("summary", help="send the daily summary")
    s.add_argument("--day", help="YYYY-MM-DD (default: today)")
    s.set_defaults(func=_summary)

    s = sub.add_parser("approve", help="open the pin PR for an approved card")
    s.add_argument("--card", required=True, dest="card_id")
    s.set_defaults(func=lambda a: _run("approve", I.release_open_pr, a.card_id))

    s = sub.add_parser("verify", help="re-check a receipt: --files <copy> <previous> <receipt>, or --from <url>",
                       usage="pagelog verify (--files COPY PREVIOUS RECEIPT | --from URL)",
                       epilog="--files <copy> <previous> <receipt>: re-check local files (previous is required). "
                              "--from <url>: re-check a public receipt.")
    s.set_defaults(func=lambda a: 0)  # real work is in main(): verify's own parser owns its options

    s = sub.add_parser("scan", help="scan for keys and logins")
    s.set_defaults(func=_scan)

    s = sub.add_parser("breach-check", help="run the assumed-breach check")
    s.set_defaults(func=lambda a: _run("breach-check", lambda: I.scan_breach_check(I.scan_policy_exit())))

    s = sub.add_parser("config", help="change the private config")
    cs = s.add_subparsers(dest="config_command", metavar="action", required=True)
    c = cs.add_parser("set", help="config set <key> <value>")
    c.add_argument("key")
    c.add_argument("value", nargs="?")
    c.add_argument("--stdin", action="store_true", help="read the value from one stdin line")
    c.set_defaults(func=_config_set)

    s = sub.add_parser("secrets", help="store a secret's SHA-256")
    ss = s.add_subparsers(dest="secrets_command", metavar="action", required=True)
    c = ss.add_parser("set", help="secrets set <name>; 64-hex SHA-256 on stdin")
    c.add_argument("name")
    c.set_defaults(func=_secrets_set)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["verify"] and argv[1:2] not in (["-h"], ["--help"]):
        return _verify(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
