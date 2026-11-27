# Deploy to the product Sprite

Two scripts for the controller. Both need the `sprite` CLI and `rsync` on the laptop.

| Script | When | What it does |
|---|---|---|
| `deploy.sh` | once, with the builder's yes | Node and npm check, code sync, `uv sync`, connector check, `secrets.toml`, `config.toml`, sleep and wake check, `pagelog watch list` |
| `redeploy.sh` | after each merge that touches runtime code, with the builder's yes | code sync and `uv sync` only |

## Usage

```
deploy/deploy.sh   (--dry-run | --live) --sprite <name> --chat-id-file <path>
deploy/redeploy.sh (--dry-run | --live) --sprite <name>
```

- `--dry-run` prints every step and runs nothing on the Sprite. It writes only to a new temp folder, and deletes that folder at exit (live runs too).
- `--live` is required for a real run. With neither flag, the script refuses to run.
- The scripts stop at the first error. They never retry, also not after a 403 or an unknown result.

## Inputs

All inputs come from arguments or the environment. Nothing private is in these files.

| Input | Used by | Notes |
|---|---|---|
| `--sprite hack-pagelog` | both | the only accepted name; another target needs a ticket |
| `--chat-id-file <path>` | deploy | private file with the Telegram chat id: plain text, or JSON with `telegram_chat_id`. The value goes through a pipe to `pagelog config set chat_id` on the Sprite. It goes to `pagelog config set chat_id --stdin`, so it is never printed, logged or on a command line. |
| `DEMO_PRICING_URL` | deploy | https URL of the controlled test page. Sent on stdin (`config set <key> --stdin`) and shown only as `<DEMO_PRICING_URL>`. Later moves go through `pagelog config set`. |
| `OPENROUTER_PRICING_URL` | deploy | https URL of the OpenRouter pricing page. Sent on stdin, shown only as `<OPENROUTER_PRICING_URL>`. |
| `AZURE_SECTION_START`, `AZURE_SECTION_END` | deploy | optional section markers for the Azure Functions page |
| `SPRITE_ORG` | both | optional organization: a-z, 0-9 and `-`, not starting with `-` |
| `PAGELOG_REMOTE_CODE_DIR` | both | code folder on the Sprite, default `/home/sprite/pagelog-src`. Must be an absolute path under `/home/sprite/`, with no `.` or `..`, and never `/home/sprite/pagelog`, inside it or a parent of it (the sync deletes extra files in this folder). |
| `PAGELOG_IDLE_WAIT` | deploy | seconds with no command before the wake check, default 90 |

## Layout on the Sprite

- Code: `/home/sprite/pagelog-src` (the committed files of `HEAD`, through `git archive`, then `rsync --delete`).
- Data: `/home/sprite/pagelog` (`config.toml`, `secrets.toml`, `cache/`, `cards/`, `ledger.jsonl`, `tg_seen.jsonl`). The code sync never writes there. The rsync excludes also protect these names.

## Watches written by `deploy.sh`

`demo-pricing`, `hacksgiving`, `azure-functions` (render wait 3000 ms, region note), `openrouter-pricing`, `axios` (npm) and `pagelog-test-package-harmless` (npm). The six-hour cadence belongs to the cron job, not to `config.toml`.

## Needs ticket 05d

`pagelog config set <key> --stdin` comes from ticket 05d. Merge this branch after 05d.

## Free checks only

`deploy.sh` makes no paid call. It does not run `pagelog check`. Its checks:

- Each Sprite check passes only when its output holds a fixed text, because no doc says the remote exit code comes back unchanged.
- `GET /v1/gateway/list` through `core.gateway.urls()`: exactly one connection per provider. It prints providers and counts only.
- `core.config.load()`: watch slugs and "chat id set: yes".
- No Task holds the Sprite: `/v1/tasks` on the Sprite socket must return exactly `{"tasks":[]}`, else the deploy stops. After an idle wait, `sprite list` prints only the name and its state word (never the URL), and one command wakes it.
- `pagelog watch list`, only when the router has that subcommand. Until then the step says "not built yet" and the deploy still passes. The output is checked on the Sprite for the chat id before it is printed.
