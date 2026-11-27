# One-tap pin PR

Status: not built (tickets 12, 13a, 13b, 20, 21).

## Sub-features

Screens: Telegram app; GitHub PR page. Actions, not built:

- Tap Approve (Decline in a test).
- Read the confirmation.
- Open the PR.
- Read the pin-only diff (exact versions, lockfile unchanged except the pin).

## How to get to it (user POV)

From the fix card, tap Approve. Open the PR link in the confirmation.

## Driving it with verify.py

Default mode: run `release.open_pr` on fixtures and check the diff is pin-only. Live (builder only): real tap, real PR on the demo repo; check the PR diff through the GitHub page and the receipt with `approve`.

## Gotchas

- A second tap and an expired card must refuse; test both.
- A PR on a real repo is an outward action.
