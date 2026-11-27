# `/` with the re-check box (judge path)

Status: not driven live yet. The service serves `/` (`pagelog/service/app.py:104-116`, `:269`).

## Sub-features

Screen: browser on `/`. Actions, none driven live yet:

- Read the one-sentence product line.
- See the video line (present, and the real link plays).
- Read the latest receipts.
- Paste a receipt id in the re-check box and submit.
- Open a `/verify` link.

## How to get to it (user POV)

Open the public service URL in a fresh browser with nothing logged in.

## Driving it with verify.py

`verify.py live pages --live` (builder only, read only, free) checks that `GET /` through the public URL answers 200. It does not load a browser, paste an id or check the `POST /check` redirect; that is still not driven. Default mode must label sample data on screen (screen honesty rule).

## Gotchas

- No button or form may look like it works when it does not. Sample data needs a visible "sample data" label.
- The service sleeps when idle; the first call wakes it.
