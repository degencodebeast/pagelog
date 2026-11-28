---
name: verify
description: Verify Pagelog (a page-change watcher with a Telegram alert, a Sprite service and a web page) by driving the real check path. Use before you call a Pagelog change done, at the merge gate, and before a recording. Default mode is offline and free.
---

# Verify Pagelog

One helper does everything: `.claude/skills/verify/verify.py`. Call it from the repo root. Do not write other verification scripts.

```
verify.py {doctor|unit|budget|scene <name>|live <name> --live|cleanup} [--evidence DIR]
```

The evidence folder comes from `--evidence DIR` or the `PAGELOG_EVIDENCE` env var. It lives outside the repo. Cleanup never deletes it.

Default mode (offline, free): `verify.py scene page-loop --evidence DIR` (or `scene axios-replay`). It runs Doctor, the unit tests, `pagelog budget` and a fixture drive, then prints `PASS page-loop (watch.job chain, default mode)` or `FAIL`. The helper sets `UV_OFFLINE=1` and unsets `VIRTUAL_ENV` itself.

Live mode makes paid calls and sends a real Telegram message. The builder starts it. It refuses unless you pass `--live` and `PAGELOG_LIVE=1`. Never set those yourself. The live `pages` scene is read only and free, but it keeps the same gate.

## Launch

The surfaces are the `pagelog` command (`pagelog check --watch <slug>`, `pagelog budget`) and the web service on the Sprite.

- Default: `uv run pagelog budget` (the first `uv run` installs the package offline into `.venv`). Ready means it prints a JSON line with `spent_usd`.
- The helper gives the command a throwaway `HOME`, so `~/fullloop` state is not created or touched.
- A real check runs only on the Sprite, because it needs the gateway. That is live mode.
- On the Sprite (TC60), start the command only as `.venv/bin/pagelog` or with the prefix `sprite exec -s <sprite> -- uv run --no-sync`. A plain `uv run` syncs and can change the installed packages.
- Home and config: `pagelog.core.home()` (`pagelog/core/__init__.py:13`) is `$PAGELOG_HOME`, else the fixed `/home/sprite/pagelog`. It never reads the working folder. `config.toml`, `secrets.toml`, `cache/`, `cards/` and `ledger.jsonl` sit there. The gateway URL is absolute (`pagelog/core/gateway.py:11`). `scan/breach.py:31` and `design/__init__.py:8` find files relative to the source tree, so start the runner from `/home/sprite/pagelog-src`. The live drive does not rely on the working folder of `sprite exec`: it uses the `cd` form below.

The service (`pagelog/service/__init__.py:6-12`) is a Sprite service, never a plain `uv run`:

```
sprite-env services create pagelog \
    --cmd /home/sprite/pagelog-src/.venv/bin/uvicorn \
    --args "pagelog.service.app:app,--host,0.0.0.0,--port,8080" \
    --dir /home/sprite/pagelog-src --http-port 8080
```

- Ready line: `GET /` answers 200 with the home page (`pagelog/service/app.py:269`).
- Public URL: the config key `public_url`, `https://` with no trailing slash, or empty for relative links (`pagelog/core/config.py:34-40`). It lives in `config.toml` on the Sprite. The skill never writes its value.
- Routes (`pagelog/service/app.py:268-278`). No route makes a paid call; `/cron` and `/tg` start child jobs that do (`app.py:6-7`):
  - `GET /`: the latest 20 receipts, the re-check box and the claims (`app.py:38`, `app.py:104-116`). Cached 60 seconds.
  - `POST /check`: form field `id`; 303 to `/verify/<id>`, 400 for a bad id, 404 for an unknown one (`app.py:138-150`).
  - `GET /verify/<watch>/<YYYYMMDDTHHMMSSZ>`: the re-check page with the result word (PASS, MISMATCH, RULES CHANGED, RECORD ONLY). `/receipt.json`, `/copy` and `/previous` after the id download the files (`app.py:39-40`, `app.py:169-193`).
  - `GET /demo/pricing`: the demo page from the Pagelog home, else 404 (`app.py:205-209`).
  - `POST /cron?job=check|summary`: header `X-Pagelog-Cron`; 401 without the right secret (`app.py:36-37`, `app.py:228-229`). 202 starts the job, 429 inside 5 minutes or while it runs, 400 for another job.
  - `POST /tg`: header `X-Telegram-Bot-Api-Secret-Token`; 401 without the right secret (`pagelog/service/tg.py:41`, `tg.py:130-131`).
  - Limits: a body over 64 KB is 413; `/`, `POST /check` and `/verify/*` share 300 requests a minute, 429 above it (`app.py:3-5`).

## Doctor

`verify.py doctor`. Read only, offline, no permission dialog. It lists each check with ok, FAIL, warn or info:

- macOS, `uv` version, the pinned Python is available offline.
- `pagelog/check.py` and `tests/fullloop` exist; the `.venv` command is installed (info).
- An evidence folder was given.
- Screen-recording permission, read with `CGPreflightScreenCaptureAccess` (never asks).
- Telegram Desktop installed, `screencapture` and `sips` exist, `sprite` CLI on PATH (it is not run).
- The live gate is closed.

FAIL stops the run. warn only matters for live mode.

## Drive

Default drive of the page-loop scene (`verify.py scene page-loop`):

1. `uv run pytest -q tests` (offline unit tests).
2. `uv run pagelog budget` on a fresh HOME: spent 0.0.
3. Fixture drive of the ticket 15 chain (`pagelog.watch.job`, the code behind `pagelog check --watch`) in a throwaway `HOME`, with the same fakes as `tests/integration/page_loop/page_world.py`. Faked: Apify and Telegram (one mock gateway transport), the scorer, the Box (`MemoryBox`), the clock and the scan. Real: the fetch, clean, diff and verdict rules, the receipt, the alert text, the ledger and the budget. The drive stops with an error if the gateway transport or the Box is not a fake, and it restores every patched value when it ends. Five steps: baseline copy (FIRST COPY); cosmetic markup edit (NO CHANGE, no message, no score call); wording edit with the scorer at 0 (IGNORED, no message, one score call); price edit (ALERT, one message with the changed prices and the cost line); empty page (UNKNOWN, one message with the reason and "Hash: none, no copy saved.", no new score call). It prints `PASS page-loop (watch.job chain, default mode)`.

`_drive` is internal; run it only through the scene command.

Default drive of the axios-replay scene (`verify.py scene axios-replay`): steps 1 and 2 are the same (unit tests, `pagelog budget`); step 3 runs in a throwaway `HOME`:

3. Fixture drive of the shipped `release.dispatch` on the saved axios record (`replay`), the same path as `tests/release/run_replay.py`. Faked: the transport (Apify, GitHub, OSV, the model), the Box, the clock and the alert module. Real: the suspect rules, the agent loop and budget hook, the pin diff check, the receipt and the ledger. It checks the saved result, not only call counts: the receipt is kind `package` with `replay` true, verdict ALERT and the rule line that names the rules fired; the rules fired and the bad and good versions match the record; the receipt cost total is above 0 and equals the ledger settles; no seen-pointer file is written; no call reaches the Telegram gateway path and the fixture alert module makes one fix card. It prints `PASS axios-replay (default mode)`, or `FAIL axios-replay: <the first failed check>`.

Live drive (builder only): it runs the ticket 15 chain, `pagelog check --watch <slug>`. Set these variables. The drive also reads `PAGELOG_EVIDENCE` (or take `--evidence DIR`) and runs the macOS tools `screencapture` and `sips`; it reads nothing else:

- `PAGELOG_LIVE=1`.
- `PAGELOG_LIVE_CMD`: a prefix that ends in the pagelog runner on the Sprite. The helper only appends `check --watch <slug>`. Example: `sprite exec -s hack-pagelog -- bash -c 'cd /home/sprite/pagelog-src && .venv/bin/pagelog "$@"' _` (the args land after the `_`).
- `PAGELOG_LIVE_SLUG`: the watch id. It must already have a baseline copy, or the check is FIRST COPY and sends no alert.
- `PAGELOG_CROP`: `x,y,w,h` of the Telegram chat area, names outside the box.
- `PAGELOG_CRON_KEY` is only read to mask it, and only when it is 16 characters or longer (a shorter key would also hide common words). The drive never sends it.

Run `verify.py live page-loop --live --evidence DIR`. Steps:

1. Change the watched page (the builder does this).
2. The helper runs the prefix plus `check --watch <slug>` and saves the log with gateway connection ids, chat ids and the cron key masked.
3. It reads the masked stdout (a JSON list of receipts), takes the last receipt whose `watch` is the slug, and reads `verdict`, `alert.message_id`, `cost.total` and `id` from it.
4. It takes a Telegram Desktop screenshot, crops it to `PAGELOG_CROP`, and deletes the uncropped file.
5. It prints PASS only when the receipt verdict is ALERT, the receipt `alert.message_id` is set, and the cropped screenshot exists. Any other result is FAIL with a matching exit code. The builder looks at the screenshot to confirm the text matches. The builder starts it.

Live pages drive (builder only, read only, no paid call): `verify.py live pages --live --evidence DIR`. Set these variables. The drive also reads `PAGELOG_EVIDENCE` (or takes `--evidence DIR`) and `PAGELOG_CRON_KEY` for `mask()` only. It sends no secret header, cookie or body:

- `PAGELOG_LIVE=1`.
- `PAGELOG_PUBLIC_URL`: the same value as the config `public_url`. It must be `https://` and a host with an optional port: no path, user, `?`, `#` or backslash (the `pagelog/core/config.py:24` rule without its path part). Any other value stops the drive before any GET.
- `PAGELOG_LIVE_RECEIPT`: a receipt id `<watch>/<YYYYMMDDTHHMMSSZ>` whose re-check is PASS. A receipt with no copy re-checks as RECORD ONLY (`pagelog/verify/recheck.py:78`), so it fails here.

Steps: `GET /`, then `GET /verify/<receipt>`, one plain GET each. It never follows a redirect: any 3xx stops the drive with `FAIL pages (live): redirect <status>`. It prints `PASS pages (live): <receipt>` only when both answer 200 and the verify page shows the result box `<div class="code">PASS</div>` (`pagelog/service/pages.py:225-226`). Else it prints `FAIL pages (live): <the first failed check>`. Offline proof: `tests/verify_helper/test_live_pages.py` points the drive at the real app through the Starlette test client.

## Evidence

Proof standards:

- Use the real user path: the `pagelog` command and the Telegram app. No test-only endpoints. Fixtures may play only roles the user does not control (the page, Apify, the scorer).
- Capture the action and the result, not only the final screen.
- Check side effects next to the screen: the message count, the score-call count, the Box copy count, the receipt written.
- Verify what a "free" path skips by observing it. `pagelog budget` must show spent 0.0.
- Telegram is seen through a Telegram Desktop screenshot with names cropped, plus the Bot API message id in the log.
- Before saving any text, `mask()` hides gateway connection ids (`/v1/gateway/<provider>/<id>`) and chat ids.

The scene command saves its masked output to `<scene>-default-run.txt` and checks the file exists. The evidence folder must be outside the repo; the helper refuses one inside it. A scene with no driver yet fails with "no driver yet". Files: `<scene>-default-run.txt` (`page-loop` and `axios-replay`), `page-loop-live-log.txt`, `telegram-cropped.png`, `pages-live-log.txt`, `pages-live-home.html`, `pages-live-verify.html` (masked).

## Cleanup

`verify.py cleanup` (the scene command calls it). Every subcommand removes a `uv.lock` it wrote, and cleanup removes the throwaway HOME. It kills nothing by name: every step runs to completion, and the helper starts no background process. The evidence folder stays.

## Helpers

Only `verify.py`. Run `verify.py --help` for the line above. `verify.py unit` also self-tests `mask()`.

## Feature map

`features/README.md` lists every scene, its screens and the user actions on each screen, with an honest status. A screen is built only after a real drive shows it; code alone does not count. Read the map before you claim a scene passes. Today the page-loop fallback and the axios replay (default mode) and the live pages scene (`/` and `/verify`, not driven live yet) have drivers.
