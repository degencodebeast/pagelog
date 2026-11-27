# Axios replay (real incident)

Status: built (default mode); live mode after sitting 1.

## Sub-features

Screen: Telegram app. Action, not built: read the axios replay card, labelled as a replay of a real incident.

## How to get to it (user POV)

Run the replay command; the card arrives in Telegram.

## Driving it with verify.py

Default mode: `--replay` on the recorded axios fixture; check the "replay" label is in the card text. Live (builder only): send the card to the real chat, screenshot, log the message id.

## Gotchas

- The card must say it is a replay. Fixture data must not look live.
