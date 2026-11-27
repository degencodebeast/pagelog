# Deploy to the product Sprite

Three scripts for the controller. They need the `sprite` CLI on the laptop; the first two also need `rsync`, the third `curl`.

| Script | When | What it does |
|---|---|---|
| `deploy.sh` | once, before the DNS policy, with the builder's yes | Node and npm check, code sync, networked `uv sync --locked --no-dev`, connector check, `secrets.toml`, `config.toml`, sleep and wake check, `pagelog watch list` |
| `redeploy.sh` | after each merge that touches runtime code, with the builder's yes | lock check, code sync and `uv sync --locked --no-dev --offline` only |
| `set-dns-policy.sh` | once, after a redeploy, with the builder's yes | sets `dns-policy.json` as the Sprite's DNS allowlist, reads it back, proves a denied host gives layer `dns` and the gateway still works |

## Usage

```
deploy/deploy.sh   (--dry-run | --live) --sprite <name> --chat-id-file <path>
deploy/redeploy.sh (--dry-run | --live) --sprite <name> [--online]
deploy/set-dns-policy.sh (--dry-run | --live) --sprite <name>
```

- `--dry-run` prints every step and runs nothing on the Sprite. It writes only to a new temp folder, and deletes that folder at exit (live runs too).
- `--live` is required for a real run. With neither flag, the script refuses to run.
- The scripts stop at the first error. They never retry, also not after a 403 or an unknown result.

## Inputs

All inputs come from arguments or the environment. Nothing private is in these files.

| Input | Used by | Notes |
|---|---|---|
| `--sprite <name>` | all | must equal TARGET in deploy/common.sh (set it to your Sprite's name) |
| `--chat-id-file <path>` | deploy | private file with the Telegram chat id: plain text, or JSON with `telegram_chat_id`. The value goes through a pipe to `pagelog config set chat_id` on the Sprite. It goes to `pagelog config set chat_id --stdin`, so it is never printed, logged or on a command line. |
| `DEMO_PRICING_URL` | deploy | https URL of the controlled test page. Sent on stdin (`config set <key> --stdin`) and shown only as `<DEMO_PRICING_URL>`. Later moves go through `pagelog config set`. |
| `OPENROUTER_PRICING_URL` | deploy | https URL of the OpenRouter pricing page. Sent on stdin, shown only as `<OPENROUTER_PRICING_URL>`. |
| `AZURE_SECTION_START`, `AZURE_SECTION_END` | deploy | optional section markers for the Azure Functions page |
| `SPRITES_TOKEN` | set-dns-policy, live only | Sprites API token. It goes to `curl` in a mode-600 header file in the temp folder, never on a command line or in the output (`<SPRITES_TOKEN>`). |
| `SPRITE_ORG` | all | optional organization: a-z, 0-9 and `-`, not starting with `-` |
| `PAGELOG_REMOTE_CODE_DIR` | all | code folder on the Sprite, default `/home/sprite/pagelog-src`. Must be an absolute path under `/home/sprite/`, with no `.` or `..`, and never `/home/sprite/pagelog`, inside it or a parent of it (the sync deletes extra files in this folder). |
| `PAGELOG_IDLE_WAIT` | deploy | seconds with no command before the wake check, default 90 |

## Layout on the Sprite

- Code: `/home/sprite/pagelog-src` (the committed files of `HEAD`, through `git archive`, then `rsync --delete`).
- Data: `/home/sprite/pagelog` (`config.toml`, `secrets.toml`, `cache/`, `cards/`, `ledger.jsonl`, `tg_seen.jsonl`). The code sync never writes there. The rsync excludes also protect these names.

## Watches written by `deploy.sh`

`demo-pricing`, `hacksgiving`, `azure-functions` (render wait 3000 ms, region note), `openrouter-pricing`, `axios` (npm) and `pagelog-test-package-harmless` (npm). The schedule, every three hours, belongs to the cron job, not to `config.toml`.

## Needs ticket 05d

`pagelog config set <key> --stdin` comes from ticket 05d. Merge this branch after 05d.

## Free checks only

`deploy.sh` makes no paid call. It does not run `pagelog check`. Its checks:

- Each Sprite check passes only when its output holds a fixed text, because no doc says the remote exit code comes back unchanged.
- `GET /v1/gateway/list` through `core.gateway.urls()`: exactly one connection per provider. It prints providers and counts only.
- `core.config.load()`: watch slugs and "chat id set: yes".
- No Task holds the Sprite: `/v1/tasks` on the Sprite socket must return exactly `{"tasks":[]}`, else the deploy stops. After an idle wait, `sprite list` prints only the name and its state word (never the URL), and one command wakes it.
- `pagelog watch list`, only when the router has that subcommand. Until then the step says "not built yet" and the deploy still passes. The output is checked on the Sprite for the chat id before it is printed.

## DNS policy and redeploy

`dns-policy.json` allows `api.sprites.dev`, `api.osv.dev` and `registry.npmjs.org` and denies every other domain. It does not use `{"include": "defaults"}`, because that preset allows GitHub, npm, PyPI and more.

`set-dns-policy.sh` sends one `POST /v1/sprites/<name>/policy/network` with that file as the body, then one `GET` of the same path. It stops on any answer other than 200 and never retries after a 403. Then it checks on the Sprite:

- `/.sprite/policy/network.json` holds the same rules.
- `example.com` gives a `Refused` with layer `dns` (`remote_checks.py dns`, which also prints the resolver error code).
- `GET /v1/gateway/list` still passes.

The Sprite checks run the synced code, so redeploy this commit first.

### Live steps (sitting 2)

Each step needs the builder's yes and a line in the actions log first. Stop at the first failure.

0. Prove the offline install before the policy. Run `deploy/redeploy.sh --live --sprite <your-sprite>` (offline `uv sync`), then force a rebuild of the project from the Sprite's uv cache: `sprite exec -s <your-sprite> -- bash -lc 'cd /home/sprite/pagelog-src && uv sync --locked --no-dev --offline --reinstall-package pagelog'`. Both must succeed (this covers the `uv_build` build backend). Else stop: the policy is not set. If the redeploy stops with "no installed-lock marker" (a Sprite deployed before the marker existed), run `redeploy.sh --live --sprite <your-sprite> --online` once first, then the offline redeploy.
1. `deploy/set-dns-policy.sh --live --sprite <your-sprite>`, with its output saved as the ticket evidence.

On the Sprite every process starts Pagelog as `.venv/bin/pagelog` or `uv run --no-sync`, never a plain `uv run`. To clear the policy, POST `{"rules": []}` (no enforcement); that needs the builder's yes too.

### How the venv is installed

- `deploy.sh` runs before the policy. It runs a networked `uv sync --locked --no-dev`: the exact versions in `uv.lock`, without the dev group (`pytest`, `hypothesis`). `--locked` (not `--frozen`) also stops when `uv.lock` does not match `pyproject.toml`; it works offline too.
- `redeploy.sh` runs `uv sync --locked --no-dev --offline` against the persistent venv on the Sprite. It never downloads, so it works with the policy on, as long as no runtime package changed.
- After a good sync, both write the installed-lock marker `/home/sprite/pagelog-src.installed-uv.lock` (a copy of the `uv.lock` just installed, beside the code folder, so the code sync never touches it). A failed sync leaves the old marker.
- If the code sync worked but `uv sync` failed, the script stops: the new code is on the Sprite with the old venv. Do not start or restart the service then. Fix the cause and redeploy; the lock check sees the change, because the marker is still the old one.
- Every later Sprite step uses `uv run --no-sync`. A plain `uv run` (also `--locked`) installs the dev group first, which needs PyPI.

### Lock check before each redeploy

With the policy on, PyPI is denied. So `redeploy.sh` first reads the installed-lock marker and `/.sprite/policy/network.json` from the Sprite, and compares the runtime packages (the project's dependencies and all they pull in, never the dev group) with `uv.lock` in `HEAD` (`lock_runtime.py`). Nothing is synced before this check.

| Runtime packages | DNS policy | Result |
|---|---|---|
| unchanged (a dev-only change counts as unchanged) | on or off | sync and offline `uv sync` |
| changed | on | STOP: "a short policy lift needs the builder's yes; this script never lifts it" |
| changed | off | STOP: run `redeploy.sh --online` with the builder's yes |

A runtime change with the policy on needs these steps, each with the builder's yes and a line in the actions log:

1. Lift the policy: POST `{"rules": []}` to the same path (no enforcement).
2. `deploy/redeploy.sh --live --sprite <your-sprite> --online`. It refuses to run while a policy is on.
3. `deploy/set-dns-policy.sh --live --sprite <your-sprite>` sets the list again and proves it.

No script lifts the policy or widens the list.
