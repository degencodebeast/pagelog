"""The one place where modules meet.

Modules call each other only through the `*_` functions below. Each function
forwards to the module that implements it; until that module exists the call
raises NotImplementedError. A contract test checks that every implementation
keeps the signature declared here.

Naming: `<module>_<function>`, for example `ledger_append` forwards to
`pagelog.core.ledger.append`. Names come from the system wiring document.
Results of the later modules (watch, alert, release, verify) are plain dicts
until their tickets fix richer types; a change to a signature here needs the
controller's yes.
"""
from __future__ import annotations

import functools
import importlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal, Mapping

# ---------- types ----------

Layer = Literal["our_block_list", "our_allow_list", "connector_list", "dns"]
Verdict = Literal["ALERT", "REVIEW", "IGNORED", "NO CHANGE", "UNKNOWN", "FIRST COPY"]
ReceiptKind = Literal["page", "package", "unknown", "breach", "approve"]
CopyKind = Literal["page", "npm", "release_page"]
CardState = Literal["pending", "approved", "declined", "done"]
WatchKind = Literal["page", "npm"]

Receipt = dict[str, Any]  # receipt v3 shape, see pagelog.core.receipt


@dataclass(frozen=True)
class Refusal:
    """A call that a list refused. Goes into the receipt; never retried."""
    layer: Layer
    status: int | None
    body: str
    call: str


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class GatewayError(Exception):
    """Base class for a call that did not give a usable answer."""


class Refused(GatewayError):
    def __init__(self, refusal: Refusal):
        super().__init__(f"{refusal.layer}: {refusal.call} -> {refusal.status}")
        self.refusal = refusal


class Unknown(GatewayError):
    """3xx, empty body, timeout, odd status: UNKNOWN in the receipt, no retry.
    `status` is the HTTP status of the reply when there was one, else None. `body` is the
    masked reply text cut at 500 characters, for release/pr.py only; None when no reply body
    was passed, '' for an empty reply."""

    def __init__(self, message: str, *, status: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


class NotVerified(Unknown):
    """Box stored the copy but its SHA-1 differs from ours."""


class BudgetExhausted(Exception):
    """A spend cap stops the call. str(error) is the user-facing message."""

    def __init__(self, resumes_on: str):
        super().__init__(f"budget exhausted, resumes on {resumes_on}")
        self.resumes_on = resumes_on


class TooManyReleases(ValueError):
    """More releases since the last check than the walk takes: the check gives UNKNOWN.
    str(error) is the receipt's rule text."""

    def __init__(self, count: int, cap: int):
        super().__init__(f"too many releases: {count} since the last check (at most {cap})")
        self.count, self.cap = count, cap


@dataclass(frozen=True)
class SavedCopy:
    name: str            # <UTC>.copy.md, <UTC>.copy.json or <UTC>.release-page.md
    box_path: str
    box_file_id: str
    box_sha1: str
    file_sha256: str
    cache_path: str


@dataclass(frozen=True)
class SavedReceipt:
    id: str              # <watch>/<UTC>
    name: str            # <UTC>.json
    box_path: str
    box_file_id: str
    receipt_sha256: str
    cache_path: str


@dataclass(frozen=True)
class Reservation:
    id: str
    amount_usd: float
    what: str


@dataclass(frozen=True)
class Card:
    id: str
    state: CardState
    receipt_id: str
    plan: dict[str, Any]
    created_utc: str
    decided_utc: str | None = None


@dataclass(frozen=True)
class CardSent:
    """What `alert_fix_card` returns: the card, and Telegram's `message_id` and server `date`
    (Unix seconds). The caller (release) writes them into its receipt; no function changes
    the caller's receipt in place."""
    card: Card
    message_id: int
    date: int


@dataclass(frozen=True)
class WatchConfig:
    slug: str
    url: str = ""
    kind: WatchKind = "page"
    region_note: str = ""
    npm_package: str = ""
    render_wait_ms: int = 0
    section_start: str = ""
    section_end: str = ""


@dataclass(frozen=True)
class Config:
    chat_id: str = ""
    watches: tuple[WatchConfig, ...] = ()
    day_cap_usd: float = 0.10
    month_cap_usd: float = 3.00
    video_url: str = ""
    demo_repo: str = ""
    public_url: str = ""
    trust_fly_client_ip: bool = False


@dataclass(frozen=True)
class ScanResult:
    counts: dict[str, int]
    patterns: list[str]
    found: bool


# ---------- forwarding ----------

DECLARED: dict[str, tuple[str, str, Callable[..., Any]]] = {}


def resolve(module: str, name: str) -> Callable[..., Any] | None:
    """The implementation, or None when it is not built yet. Only a missing target module or a
    missing attribute counts as "not built"; any other import error is a real bug and raises."""
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name is not None and (module == e.name or module.startswith(e.name + ".")):
            return None
        raise
    return getattr(mod, name, None)


def _forward(module: str, name: str):
    """Mark a stub as the declared signature of `module.name` and forward calls."""
    def decorate(stub: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(stub)
        def call(*args: Any, **kwargs: Any) -> Any:
            target = resolve(module, name)
            if target is None:
                raise NotImplementedError(f"{module}.{name} is not built yet")
            return target(*args, **kwargs)
        DECLARED[stub.__name__] = (module, name, stub)
        return call
    return decorate


# ---------- core: clock, rules ----------

@_forward("pagelog.core.rules", "version")
def rules_version() -> str:
    """The rules version label written into every receipt."""
    ...


@_forward("pagelog.core.clock", "now")
def clock_now() -> datetime:
    """Current UTC time, timezone aware. Tests fix it with PAGELOG_NOW."""
    ...


@_forward("pagelog.core.clock", "stamp")
def clock_stamp(t: datetime | None = None) -> str:
    """UTC stamp `YYYYMMDDTHHMMSSZ` used in file names and receipt ids."""
    ...


@_forward("pagelog.core.cost", "valid_cost")
def valid_cost(x: Any) -> float | None:
    """The cost as a float when it is a finite number of 0 or more, else None (not reported)."""
    ...


@_forward("pagelog.core.cost", "valid_count")
def valid_count(x: Any) -> int | None:
    """The count when it is an int (not a bool) of 0 or more, else None (not reported)."""
    ...


@_forward("pagelog.core.cost", "apify_run_cost")
def apify_run_cost(run: dict[str, Any], cap: float) -> float | None:
    """USD from an Apify run's charged events at list price; None when it cannot be priced or is
    above `cap`, the run's own maxTotalChargeUsd."""
    ...


# ---------- core: gateway and direct ----------

@_forward("pagelog.core.gateway", "urls")
def gateway_urls() -> dict[str, str]:
    """Provider -> connector base URL, from GET /v1/gateway/list, once per process.
    Not exactly one connection per provider: raises Unknown."""
    ...


@_forward("pagelog.core.gateway", "call")
def gateway_call(method: str, url: str, body: bytes | None = None,
                 headers: Mapping[str, str] | None = None, timeout: float = 200) -> Response:
    """One call through the gateway. Never follows a 3xx, never retries.
    403 with a known body: raises Refused. 3xx, empty body, timeout, odd status: raises Unknown."""
    ...


@_forward("pagelog.core.direct", "call")
def direct_call(host: str, method: str, path: str, body: bytes | None = None,
                headers: Mapping[str, str] | None = None, timeout: float = 30) -> Response:
    """One call to a direct host (api.osv.dev, registry.npmjs.org). A DNS failure raises
    Refused with layer `dns`. Other failures as `gateway_call`."""
    ...


# ---------- core: store, receipt, ledger ----------

@_forward("pagelog.core.store", "slug")
def store_slug(name: str) -> str:
    """Watch slug `[a-z0-9-]+`; `@u/p` becomes `u-p`. Receipt ids use it."""
    ...


@_forward("pagelog.core.store", "save_copy")
def store_save_copy(watch: str, stamp: str, kind: CopyKind, data: bytes) -> SavedCopy:
    """Write the copy to Box, check Box's SHA-1 (mismatch: raises NotVerified), then to the cache."""
    ...


@_forward("pagelog.core.store", "latest_copy")
def store_latest_copy(watch: str, kind: CopyKind) -> tuple[str, bytes] | None:
    """Newest cached copy of this kind: (file name, bytes), or None. Box is never read."""
    ...


@_forward("pagelog.core.store", "read_cache")
def store_read_cache(watch: str, name: str) -> bytes:
    ...


@_forward("pagelog.core.store", "list_receipts")
def store_list_receipts(limit: int) -> list[Receipt]:
    """Latest receipts from the cache, newest first, normalised to v3."""
    ...


@_forward("pagelog.core.receipt", "new")
def receipt_new(kind: ReceiptKind, watch: str, **fields: Any) -> Receipt:
    """A v3 receipt with every key present. id is `<watch>/<UTC>`."""
    ...


@_forward("pagelog.core.receipt", "hash_block")
def receipt_hashes(saved: SavedCopy, body_sha256: str | None) -> dict[str, Any]:
    """The receipt `hashes` object for a saved copy; each hash names the bytes it covers."""
    ...


@_forward("pagelog.core.receipt", "load")
def receipt_load(source: bytes | str | dict[str, Any]) -> Receipt:
    """Read receipt v1, v2 or v3 and return the v3 shape. Never rewrites the stored file."""
    ...


@_forward("pagelog.core.receipt", "write")
def receipt_write(receipt: Receipt) -> SavedReceipt:
    """Box .json, cache .json, then one ledger line. A receipt is never rewritten."""
    ...


@_forward("pagelog.core.ledger", "append")
def ledger_append(event: dict[str, Any]) -> dict[str, Any]:
    """Add one line under a file lock. Adds `utc` and `day` (Africa/Lagos date). Returns the line."""
    ...


@_forward("pagelog.core.ledger", "read")
def ledger_read(day: str) -> list[dict[str, Any]]:
    """Lines of one day (`YYYY-MM-DD`, Africa/Lagos), oldest first."""
    ...


@_forward("pagelog.core.ledger", "reserve")
def ledger_reserve(amount_usd: float, what: str) -> Reservation:
    """Hold money before a paid call. Over the day or month cap: raises BudgetExhausted."""
    ...


@_forward("pagelog.core.ledger", "settle")
def ledger_settle(reservation: Reservation, actual_usd: float | None) -> None:
    """Replace the held amount with the real cost; None keeps the held amount."""
    ...


# ---------- core: cards, config, secrets (built by ticket 05b) ----------

@_forward("pagelog.core.cards", "get")
def cards_get(card_id: str) -> Card:
    ...


@_forward("pagelog.core.cards", "create")
def cards_create(receipt_id: str, plan: dict[str, Any]) -> Card:
    """New card in state `pending` with a one-time id."""
    ...


@_forward("pagelog.core.cards", "decide")
def cards_decide(card_id: str, decision: Literal["approved", "declined", "done"]) -> Card:
    """One locked write. `declined` and `done` are final; a repeat raises ValueError."""
    ...


@_forward("pagelog.core.cards", "reopen")
def cards_reopen(card_id: str, reason: Literal["missed", "failed to start", "job failed"]) -> Card:
    """Under the lock of `decide`: an approved card goes back to `pending`. Writes nothing and
    raises ValueError for a reason other than "missed", "failed to start" or "job failed", a state other than
    approved, or a card older than 24 hours; KeyError for an unknown card."""
    ...


@_forward("pagelog.core.config", "load")
def config_load() -> Config:
    ...


@_forward("pagelog.core.config", "set_value")
def config_set_value(key: str, value: str) -> None:
    """`pagelog config set <key> <value>`."""
    ...


@_forward("pagelog.core.config", "check_repo")
def config_check_repo(repo: str) -> str:
    """The repo when it is a GitHub owner/name, else ValueError."""
    ...


@_forward("pagelog.core.config", "public_watches")
def config_public_watches(cfg: Config) -> list[dict[str, Any]]:
    """Watch fields safe to print. The chat id is never part of it."""
    ...


@_forward("pagelog.core.secrets", "check")
def secrets_check(name: str, presented: str) -> bool:
    """True when SHA-256(presented) equals the stored hash for `name`."""
    ...


@_forward("pagelog.core.secrets", "set_hash")
def secrets_set_hash(name: str, sha256_hex: str) -> None:
    """Store a 64-hex SHA-256 only."""
    ...


@_forward("pagelog.cli", "main")
def cli_main(argv: list[str] | None = None) -> int:
    ...


# ---------- later modules (stubs until their tickets) ----------

@_forward("pagelog.scan", "run")
def scan_run() -> ScanResult:
    """Key and login scan. Counts and pattern names only."""
    ...


@_forward("pagelog.watch", "check")
def watch_check(watch_id: str | None = None, replay: str | None = None) -> list[Receipt]:
    """The check job: one watch or all; `replay` is a saved fixture path."""
    ...


@_forward("pagelog.watch", "add")
def watch_add(watch: WatchConfig) -> None:
    """Add one watch to the private config."""
    ...


@_forward("pagelog.watch", "list_watches")
def watch_list() -> list[dict[str, Any]]:
    """Watches as plain dicts. Never shows the chat id."""
    ...


@_forward("pagelog.watch", "remove")
def watch_remove(watch_id: str) -> None:
    ...


@_forward("pagelog.watch", "fetch")
def watch_fetch(watch: WatchConfig) -> dict[str, Any]:
    ...


@_forward("pagelog.watch", "clean")
def watch_clean(text: str, watch: WatchConfig) -> str:
    ...


@_forward("pagelog.watch", "diff")
def watch_diff(old: str, new: str) -> dict[str, list[str]]:
    """{"removed": [...], "added": [...]}"""
    ...


@_forward("pagelog.watch", "score")
def watch_score(change: dict[str, Any]) -> dict[str, Any]:
    ...


@_forward("pagelog.watch", "verdict")
def watch_verdict(change: dict[str, Any], score: dict[str, Any] | None,
                  rules_version: str) -> dict[str, Any]:
    ...


@_forward("pagelog.release", "dispatch")
def release_dispatch(watch: WatchConfig, replay: str | None = None) -> Receipt:
    """Check one npm watch: tags, suspect rules, then the agent when a rule fires."""
    ...


@_forward("pagelog.release", "npm_record")
def release_npm_record(package: str, cost: dict[str, Any] | None = None) -> bytes:
    """`cost["usd"]` gets the run's real cost when Apify reports it."""
    ...


@_forward("pagelog.release", "suspect")
def release_suspect(record: bytes, tags: list[str],
                    last: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """`last`: the state of the last live check the receipt used (`package.last_seen`)."""
    ...


@_forward("pagelog.release", "outcome")
def release_outcome(record: bytes, tags: list[str],
                    last: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the rules decide for one check: "verdict" (before the pin step), "bad", "good"."""
    ...


@_forward("pagelog.release", "investigate")
def release_investigate(flags: list[dict[str, Any]],
                        context: dict[str, Any] | None = None) -> dict[str, Any]:
    ...


@_forward("pagelog.release.agent", "tool_call_limit")
def release_tool_call_limit() -> int:
    """The most tool calls one agent investigation may make."""
    ...


@_forward("pagelog.release", "prepare_pin")
def release_prepare_pin(package: str, good: str, added: list[str] | None = None) -> dict[str, Any]:
    ...


@_forward("pagelog.release", "open_pr")
def release_open_pr(card_id: str) -> Receipt:
    """Opens the pin PR; on a refusal writes its own `approve` receipt."""
    ...


@_forward("pagelog.release.pr", "attempted_card")
def release_pr_attempted(card_id: str) -> bool:
    """True when an approve receipt with a `pr_attempt` entry exists for the card. KeyError for an
    unknown or unreadable card."""
    ...


@_forward("pagelog.scan.breach", "policy_exit")
def scan_policy_exit(network_json: str = "/.sprite/policy/network.json") -> int:
    """DNS policy state of this machine: 0 on, 1 off, 2 unknown. `network_json` is a test seam:
    production callers leave the default."""
    ...


@_forward("pagelog.scan.breach", "run")
def scan_breach_check(policy_exit_code: int, host: str = "example.com") -> Receipt:
    """The scripted assumed-breach check; writes its own `breach` receipt. `host` is a test seam:
    production callers leave the default."""
    ...


@_forward("pagelog.alert", "send")
def alert_send(result: Receipt) -> dict[str, Any]:
    """Telegram alert; returns {"message_id", "date", "prefix"}."""
    ...


@_forward("pagelog.alert", "fix_card")
def alert_fix_card(investigation: dict[str, Any]) -> CardSent:
    """Create the pending card and send it. The caller (release) writes `message_id` and
    `date` into the receipt; no function changes the caller's receipt in place."""
    ...


@_forward("pagelog.alert", "confirm_pr")
def alert_confirm_pr(pr_url: str) -> None:
    ...


@_forward("pagelog.alert", "daily_summary")
def alert_daily_summary(day: str) -> None:
    ...


@_forward("pagelog.verify", "recheck")
def verify_recheck(copy: bytes | None, previous: bytes | None, receipt: Receipt,
                   rules_version: str | None = None) -> dict[str, Any]:
    """PASS, MISMATCH, RULES CHANGED or RECORD ONLY. Never calls a model."""
    ...


@_forward("pagelog.verify", "from_url")
def verify_from_url(url: str) -> dict[str, Any]:
    ...
