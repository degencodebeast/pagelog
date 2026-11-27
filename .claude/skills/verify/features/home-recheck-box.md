# `/` with the re-check box (judge path)

Status: not built. No service exists yet (tickets 06, 07, 12).

## Sub-features

Screen: browser on `/`. Actions, all not built:

- Read the one-sentence product line.
- See the video line (ticket 15: present; ticket 26: the real link plays).
- Read the latest receipts.
- Paste a receipt id in the re-check box and submit.
- Open a `/verify` link.

## How to get to it (user POV)

Open the public service URL in a fresh browser with nothing logged in.

## Driving it with verify.py

Not yet. When the service exists: add a scene driver that loads `/` in a browser, pastes a receipt id and checks the redirect. Default mode must label sample data on screen (screen honesty rule).

## Gotchas

- No button or form may look like it works when it does not. Sample data needs a visible "sample data" label.
- The service sleeps when idle; the first call wakes it.
