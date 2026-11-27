# Live test-package run (fix card)

Status: not built (tickets 08, 13a, 13b, 14, 20).

## Sub-features

Screen: Telegram app. Action, not built: read the fix card: rules fired, the agent's findings, "range exposed, lockfile safe", cost, refusal count.

## How to get to it (user POV)

The test package watch sees version 1.0.1 on npm. The card arrives in Telegram.

## Driving it with verify.py

Default mode: replay the recorded release fixtures once ticket 13a exists. Live mode (builder only): publish 1.0.1, wait for the card, crop the Telegram screenshot, log the Bot API message id.

## Gotchas

- Publishing the package and the paid agent run are outward actions: the builder starts them.
- The card text is final only after ticket 08b.
