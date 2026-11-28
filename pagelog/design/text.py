"""Final words from the design export, as data. Plain text, sentence case, no em dash.

`MESSAGE` and `FIX_CARD` are the Telegram lines, one line per key, filled with str.format.
`*_ORDER` give the line order of each message. A key missing from a message (`page`,
`stopped_early`, `replay`) shows only when the receipt has that value. `PAGE` holds the words
of `/`, `/verify` and the error pages. Verdicts and re-check results stay in capitals: they
are fixed codes.
"""
from __future__ import annotations

import re

# ALERT and UNKNOWN for one check receipt.
MESSAGE = {
    "head": "Pagelog {verdict}: {watch} changed.",
    "head_unknown": "Pagelog UNKNOWN: {watch}. Pagelog could not read it, so this is not a change.",
    "head_no_fix": "Pagelog UNKNOWN: {watch}. Pagelog read the release but could not prepare a fix.",
    "page": "Page: {page}",
    "reason": "Why: {reason}",
    "changed": 'Changed: "{removed}" is now "{added}".{more}',
    "removed": 'Removed: "{line}".{more}',
    "added": 'Added: "{line}".{more}',
    "more": " {n} more {lines} changed.",
    "rule": "Why: {rule}",
    "hash": "Hash: {prefix}. The receipt holds the same hash.",
    "no_hash": "Hash: none, no copy saved.",
    "cost": "Cost: USD {total}.",
    "cost_items": "Cost: USD {total}. {items}.",
    "cost_unknown": "Cost: unknown.",
    "recheck": "Re-check: {public_url}/verify/{receipt_id}",
}
ALERT_ORDER = ("replay", "head", "page", "changed", "rule", "hash", "cost", "recheck")
UNKNOWN_ORDER = ("replay", "head", "page", "rules_fired", "reason", "hash", "cost", "recheck")

# The "Why:" phrase of a page rule, by the start of the rule text. The rule text itself stays
# in the receipt. A rule with no entry shows its own text.
PAGE_RULES = {
    "number rule:": "a number on a price or date line changed.",
    "score 2": "the scorer rated the change as important.",
    "score 1": "the scorer rated the change as worth a look.",
}
ZONE_NOTE = "Date note: {notes}."

# The "Why:" line of a package UNKNOWN with no fix, by the kind of problem that stopped the pin
# plan (Q-06e-8, Q-06e-10). Never a layer name. The raw problem stays in the receipt.
NO_FIX_TAILS = {
    "refused": "Pagelog could not prepare the fix: the gateway blocked a call it needs.",
    "npm": "Pagelog could not prepare the fix: npm failed.",
    "pin_check": "Pagelog could not prepare the fix: the pin check failed.",
    "repo_files": "Pagelog could not prepare the fix: the repo has no package.json or lockfile.",
    "no_good": "Pagelog could not prepare the fix: it found no earlier version without a warning.",
    "no_demo_repo": "Pagelog could not prepare the fix: no demo repo is set.",
    "github": "Pagelog could not prepare the fix: the GitHub read failed.",
    "bad_version": "Pagelog could not prepare the fix: the version name is not valid.",
    None: "Pagelog could not prepare the fix.",
}

FIX_CARD = {
    "replay": "REPLAY of a saved record, not a live check.",
    "suspect": "Pagelog ALERT: {name} {bad} looks wrong.",
    "rules_fired": "It {rules}.",
    "agent_found": "The agent found: {found}",
    "stopped_early": "The agent stopped at its cost cap.",
    "stopped_tool_limit": "The agent stopped at its limit of {calls}.",
    "stopped_request_limit": "The agent stopped at its request limit after {calls}.",
    "your_repo": "{exposure}",
    "fix": "Fix: pin it to {good}, the last good version. Approve opens the PR.",
    "refused": "Blocked calls: {count}",
    "refused_layers": "Blocked calls: {count}, {layers}",
}
# The agent line when the agent has no finding, by the reason the run stopped (the run's
# `stop`; None is a run that ended with no summary).
AGENT_NONE = {
    None: "The agent found nothing more in its {calls}.",
    "none_none": "The agent found nothing more.",
    "tool_limit_none": "The agent stopped at its limit before any tool call gave a result.",
    "tool_limit": "The agent found nothing more in its {calls}.",
    "cost_cap": "The agent stopped at its cost cap.",
    "budget": "The agent did not run because the daily budget is spent.",
    "failed": "The agent run failed, so it found nothing more.",
}
TOOL_CALLS = {"one": "1 tool call", "many": "{n} tool calls"}
FIX_CARD_ORDER = ("replay", "suspect", "rules_fired", "agent_found", "stopped_early",
                  "your_repo", "fix", "refused", "hash", "cost", "recheck")

# One plain phrase per suspect rule id, verb first. Phrases that share a verb with the phrase
# before them drop it: "adds a dependency, ms 2.1.3, and an install script ...". The rule ids
# stay exact in the receipt and the PR body. An unknown id shows the id itself.
RULE_PHRASES = {
    "new_dependency": "adds {deps}",
    "new_install_script": "adds an install script that runs when the package installs",
    "no_matching_tag": "has no git tag for this version",
    "trusted_publisher_dropped": "drops its trusted publisher and its provenance",
    "repository_changed": "names a different source repository",
    "repository_dropped": "drops its source repository",
    "version_removed": "removes a version that was in the registry",
}
DEPENDENCY = {"none": "a dependency", "one": "a dependency, {dep}",
              "many": "{n} dependencies, {deps}"}

# The exposure line, from the two parts of `package.exposure` ("<range part>; <lock part>").
# {bad} and {good} are the card's versions; a part with no entry shows its own words.
EXPOSURE = {
    "range allows": "Your package.json accepts {v}.",
    "range does not allow": "Your package.json does not accept {v}.",
    "not a direct dependency": "Your package.json does not list it directly.",
    "range not read": "Pagelog could not read the range in your package.json.",
    "lockfile pins good": "Your lockfile still holds {v}, so nothing has changed yet.",
    "lockfile pins bad": "Your lockfile holds {v}, the version that looks wrong.",
    "lockfile pins": "Your lockfile holds {v}.",
    "lockfile also holds": "It also holds {v}, the version that looks wrong, under another package.",
    "lockfile holds": "Your lockfile holds {v} under other packages.",
    "no lockfile entry": "Your lockfile has no entry for it.",
    "lockfile not read": "Pagelog could not read your lockfile.",
    "not checked": "Pagelog did not check your repository.",
}

# Inline buttons under a fix card (Telegram draws them), and the replies after a tap.
# A second tap on a used card sends no new message.
BUTTONS = {"approve": "Approve", "decline": "Decline"}
REPLY = {"approved": "Pin PR opened: {pr_url}. Review and merge it on GitHub.",
         "declined": "Declined. Pagelog opened no PR."}

# Words a line shows when the receipt has no value.
EMPTY = {"rule": "not stated", "rules_fired": "fired no rule", "found": "nothing",
         "exposure": "not checked"}

SUMMARY_HEAD = ("Daily summary for {day}, 19:00 to 19:00 Lagos. "
                "{n} REVIEW: checks that need a look.")
CUT_NOTE = "This message was cut. The full record is in the ledger."

# Cost item names as code writes them -> the vendor-named words on screen. Exact names only,
# so a number never names the wrong work. An item with no entry shows its raw name.
COST_NAMES = {
    "apify fetch": "Apify fetch",
    "apify npm record": "Apify npm record",
    "apify npm_record": "Apify npm record",
    "apify release_page": "Apify release page",
    "scorer": "OpenRouter score",
}
# The agent's item: "anthropic <model> (<tokens> in, <tokens> out)".
AGENT_ITEM = re.compile(r"anthropic \S+ \(.*\)")
NO_NAME = "item"  # the word templates.cost_line uses for an item with no name


# The cost line names each vendor once, with its items summed: "Apify 0.00025 for 5 reads".
# Item name -> (vendor words, the word for one item or None for no count).
VENDORS = {"Apify": ("Apify", "read"), "OpenRouter": ("OpenRouter score", None),
           "Anthropic": ("the Anthropic agent", None)}
COUNT = {"one": "{usd} for 1 {unit}", "many": "{usd} for {n} {unit}s"}


def cost_vendor(what: object) -> tuple[str, str | None]:
    """Vendor words and count unit of one cost item, for the Telegram cost line."""
    name = cost_name(what)
    for vendor, words in VENDORS.items():
        if name == vendor or name.startswith(vendor + " "):
            return words
    return name, None


def cost_name(what: object) -> str:
    """Screen name of one cost item. Never empty, never raises."""
    raw = "" if what is None else str(what).strip()
    if not raw:
        return NO_NAME
    if raw in COST_NAMES:
        return COST_NAMES[raw]
    if AGENT_ITEM.fullmatch(raw):
        return "Anthropic agent"
    return raw


PAGE = {
    "name": "Pagelog",
    "footer": "Read only. No paid call runs on this page.",
    "sample": "sample data",
    # /
    "sentence": ("Pagelog is an agent on a Fly.io Sprite that holds no keys. It watches the "
                 "packages and pages you depend on, proves what changed, and gives you the fix."),
    "video": "Watch the 3-minute video",
    "video_coming": "Video coming",
    "receipts": "Latest receipts",
    "receipts_empty": "No receipts yet.",
    "columns": ("Verdict", "Watch", "UTC time", "Hash prefix and witness", "Cost",
                "Re-check link"),
    "no_verdict": "no verdict",
    "replay": "replay",
    "rules": "rules {rules_version}",
    "time": "{utc} UTC",
    "no_copy": "no copy",
    "no_alert": "No alert sent",
    "sent_to": "Sent to Telegram at {utc} UTC",
    "sent_no_copy": "Alert sent, no copy to witness",
    "cost_total": "USD {total}",
    "no_paid_call": "no paid call",
    "recheck_link": "Re-check",
    "kinds": {"page": "page", "package": "npm package", "breach": "breach check"},
    "form_title": "Check it yourself",
    "form_label": "Receipt id",
    "form_button": "Re-check",
    "form_help": ("Paste a receipt id from the list above. The re-check is free and never "
                  "calls the model."),
    "claims_title": "What this proves, and what it does not",
    "claims": (
        ("Re-checkable.", "Anyone can re-check a receipt for free. A re-check computes the "
         "verdict again from the saved copies, the saved score and the rules version. It "
         "never calls the model."),
        ("What a hash proves.", "The copy you download matches the 16-hex hash prefix sent "
         "in its alert. Telegram's server timestamp on that alert shows when the hash "
         "existed."),
        ("What a suspect release means.", "Code rules flag a release that adds a dependency, "
         "adds or changes an install script, drops its trusted publisher, has no matching "
         "git tag, or changes its repository. A dropped repository field asks for a "
         "review, never an alert alone. A removed version asks for a review, or an alert "
         "when Pagelog had flagged that version. A flag claims only what its rule found."),
        ("", "Every cost names its vendor."),
        ("", "Pagelog labels every replay."),
    ),
    # /verify
    "back": "All receipts",
    "result_label": "Re-check result",
    "receipt_label": "Receipt",
    "rule_line": "Rule: {rule}",
    "rules_fired_line": "Rules fired: {rules}",
    "breach_rule": "A breach check records refusals only",
    "witness_sent": "Telegram's server timestamp, the outside witness of when this hash existed.",
    "witness_none": "No alert, so this receipt has no outside witness.",
    "total": "Total",
    "PASS": "The saved copies, the saved score and rules {rules_version} give the same "
            "verdict: {verdict}.",
    "PASS_package": "The saved npm record and tag list give the same rules fired under rules "
                    "{rules_version}: {rules}.",
    "MISMATCH": "The copy does not match its hash. Reason: {reason}.",
    "RULES CHANGED": "This check used rules {rules_version}. Today's rules are rules {today}.",
    "today_label": "Today's result, not the receipt's verdict",
    "today": "Today's result under rules {today}: {verdict}.",
    "RECORD ONLY": ("This receipt has no copy. Pagelog checks only the record itself. Its own "
                    "hash and fields match."),
    "hashes": "Hashes",
    "file_sha256": "file_sha256 of the copy",
    "file_sha256_now": "file_sha256 of the copy, computed now",
    "prefix_sent": "16-hex prefix sent in the alert",
    "prefix_from_record": "(no alert sent, so the prefix comes from the record)",
    "prefix_match": "prefix matches the copy",
    "prefix_no_match": "prefix does not match the copy",
    "previous_sha256": "Previous copy, body_sha256",
    "box_sha1": "Box SHA-1",
    "box_sha1_note": "upload check",
    "no_copy_hashes": "No copy, so there are no copy hashes. The record's own hash and fields match.",
    "change": "Change",
    "removed": "Removed",
    "added": "Added",
    "suspect_release": "Suspect release",
    "last_good": "Last good version",
    "your_repo": "Your repo",
    "refusals": "Refusals",
    "no_refusals": "No refused calls.",
    "refusal_fields": ("Call", "Layer", "Status", "Body"),
    "injection_flags": "Injection flags",
    # after the bold source label, for example "Package README"
    "injection_row": {"one": '{count} line flagged: "{text}"',
                      "many": '{count} lines flagged: "{text}"'},
    "injection_note": "Flags only. They never change the verdict.",
    "no_injection_flags": "No injection flags.",
    "key_scan": "Key scan: {result} ({patterns} key patterns, {logins} login files)",
    "key_scan_clean": "no known key pattern found",
    "downloads": "Downloads",
    "download_copy": "Copy",
    "download_previous": "Previous copy",
    "download_receipt": "Receipt",
    "laptop": "Re-check it on your laptop",
    "laptop_cmd": "pagelog verify --files <copy> <previous> <receipt>",
    "laptop_cmd_from": "pagelog verify --from <url>",
    # error pages
    "400_title": "That is not a receipt id",
    "400_body": "A receipt id looks like the ones in the list on the home page.",
    "404_title": "No such receipt",
    "404_body": "Check the id and try again.",
    "429_title": "Too many requests",
    "429_body": "Wait a minute, then try again.",
    "error_back": "Back to all receipts",
}
