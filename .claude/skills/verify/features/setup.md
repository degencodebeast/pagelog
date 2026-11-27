# Setup (terminal on the Sprite)

Status: not driven live yet. `pagelog watch list` and `pagelog scan` exist (`pagelog/cli.py:161`, `:189`).

## Sub-features

Screen: terminal on the Sprite. Actions, all not built:

- Run `pagelog watch list` (no chat id shown).
- Run the key and login scan.
- Read "nothing found".

## How to get to it (user POV)

Open a terminal on the Sprite and type the commands.

## Driving it with verify.py

Not yet. Needs a Sprite, so it is live mode only. Default mode can test the scan on fixtures once it exists.

## Gotchas

- The chat id must never appear in output or in the evidence files.
