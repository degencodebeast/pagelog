# Page-loop fallback

Status: partly built. `pagelog check --watch <slug>` exists. Default mode drives the page loop with fixtures. The live run (phone screen) and the JS-page hand check are not done.

A watched page changes; Pagelog fetches it, keeps a dated copy, diffs, scores, and alerts. Used only if the release gate fails.

## Sub-features

Screens: Telegram app, terminal. Actions:

| Action | Status |
|---|---|
| Read the ALERT with its cost (price or date number changed) | built (fixture proof; live run by the builder) |
| See no message for the cosmetic edit (IGNORED) | built (fixture proof) |
| Read the UNKNOWN message "not a change" after a failed fetch | built (fixture proof) |
| Alert carries the copy's 16-hex SHA-256 prefix | not built |
| Run the `curl` grep and the hand check on the JS page | not built (manual) |

## How to get to it (user POV)

The user edits the watched page, waits for the check (or runs `pagelog check --watch <slug>` on the Sprite), and reads Telegram.

## Driving it with verify.py

- Default: `verify.py scene page-loop --evidence DIR`. Expect `PASS page-loop (default mode)`.
- Live (builder only): `verify.py live page-loop --live --evidence DIR` with `PAGELOG_LIVE=1`. It runs `pagelog check --watch <PAGELOG_LIVE_SLUG>` (the ticket 15 chain) through `PAGELOG_LIVE_CMD` and reads the new receipt. Expect PASS, a cropped Telegram screenshot and the receipt `alert.message_id`. Variables: see SKILL.md (`PAGELOG_CROP` included).

End state that proves it: ALERT sends exactly one message with the cost line; IGNORED sends none; UNKNOWN sends one "not a change" message, makes no score call and saves no Box copy.

## Gotchas

- Real checks run only on the Sprite (gateway). Locally, only `pagelog budget` runs.
- Telegram fetches a link in the message for a preview; send alerts with previews off.
- A live run spends real money (day cap USD 0.10; each fetch is capped at USD 0.05).
