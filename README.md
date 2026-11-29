# Pagelog

Pagelog watches the pages and npm packages you depend on. It holds no keys, it cannot erase the copies it keeps in Box, and anyone can re-check its verdicts.

What is new: Pagelog's agent reads attacker-written release text on purpose. So Pagelog holds no API keys, and the Fly gateway adds the login to every connector call. If a poisoned release steers the agent, path rules in your Fly account still refuse a merge, a write to `main`, and a delete or overwrite of its saved copies in Box. The Sprite has no credentials to change those rules.

Video: [TAKE: video length] ([TAKE: video link])

Pagelog catches what a build does not show.

Pagelog runs on a Fly.io Sprite. When a page changes a price or a date, or a new npm release looks like a takeover, it sends a Telegram alert. Each alert carries a receipt that anyone can re-check for free at `/verify`.

## Why a build is not enough

On 31 March 2026, axios 1.14.1 on npm carried a `postinstall` script that downloaded a remote access program. CI runs at Block's elasticgraph and at Backstage ran that version. Network monitoring found them, not the build. Datadog Security Labs, in its vendor analysis, reports that the payload then deleted its own `setup.js` and put back a clean `package.json`, so the installed package showed no trace of the script. Sources are in the claims table.

## What it watches

- Web pages. Each check saves a dated copy of the page and compares it with the last copy. Code rules and a small model score decide if a change matters, for example a price or a date.
- npm packages. Each check reads the package record from the npm registry and the tag list of its GitHub repository. Code rules flag a release that adds a dependency, adds or changes an install script, drops its trusted publisher, has no matching git tag, or changes its repository. A dropped repository field asks for a review, never an alert alone. A removed version asks for a review, or an alert when Pagelog had flagged that version.

A flagged release gets a fix card in Telegram. When you approve the card, Pagelog opens a PR on your repository that pins the last good version. Pagelog has no merge call. You merge the PR yourself.

## Results so far

These counts come only from receipts that exist. They are not a rate.

- axios 1.14.1: flagged, on a replay of a labelled record. Rules fired: new dependency (`plain-crypto-js`), no matching tag, trusted publisher dropped. "Trusted publisher dropped" fired on this replay only. No live check has fired it. Receipt: [TAKE: receipt link]
  - The record is the fixture `tests/fixtures/13a/axios_replay.json`, SHA-256 `2c8571ad61ab783f38d014c292080012c173548bb2742435be95c069a5558458`. Its versions 1.13.5, 1.13.6 and 1.14.0 are real registry entries, with emails removed. The 1.14.1 entry is staged from the incident sources, because 1.14.1 is gone from the registry. It carries no registry metadata, so "trusted publisher dropped" reads that absence. `tests/fixtures/13a/README.md` lists the sources.
- `pagelog-test-package-harmless` 1.0.1: flagged, live. Receipt: [TAKE: receipt link]
- `pagelog-test-package-harmless` 1.0.4: not flagged, live. Receipt: [TAKE: receipt link]

[TAKE: more live results from the takes, each with its receipt link]

## A page receipt

A price change on the test pricing page, with its receipt: [TAKE: page receipt link]

## How it runs

- Pagelog runs on a Fly.io Sprite. Every connector call goes through the Fly gateway at `https://api.sprites.dev/v1/gateway`. The connectors are Apify for page fetches, Telegram, GitHub, Anthropic for the release agent, OpenRouter for the page scorer (model `typesafe/jev-router`), and Box for saved copies. The gateway holds the connector logins. Pagelog sends no API key.
- The Sprite's DNS policy file allows three hosts: `api.sprites.dev`, `api.osv.dev` and `registry.npmjs.org`. It denies every other domain. The policy is not switched on yet. [TAKE: host row, only after the bypass test passes]
- A Sprite pauses when idle and wakes on the next request. A cron job outside the Sprite (examples/cron-workflow.yml) calls `/cron` every 3 hours; that request wakes the Sprite and starts the check. A job runs at most once every 5 minutes.
- Two spend caps stop paid calls. The code defaults are USD 0.10 a day (`day_cap_usd`) and USD 3.00 a month (`month_cap_usd`). This deployment sets [TAKE: deployed caps from the live config, USD 0.20 a day and USD 4.50 a month]. When the day cap is spent, checks pause until the next day.
- The release agent has six read tools and no write, merge or Box tool. Its tool call limit is six.

## Why Apify

- Page watches fetch each page through the Apify connector (actor `apify~web-fetch`). A watch can set a render wait (`render_wait_ms`) for a page that fills in its prices with JavaScript.
- The npm record of a watched package is read through Apify too, as the raw registry body. So are a version's manifest and its release page, for the release agent.
- These Apify reads go through the gateway, so they also pass its allow list.
- Two hosts are reached directly: `api.osv.dev` for OSV queries, and `registry.npmjs.org` for the npm command that rewrites the lockfile for a pin PR.
- Example: [TAKE: Azure JS-rendered page result, where a plain fetch would miss the price]

## Why a Sprite

- The Sprite holds no key. Pagelog sends no API key on a model call, and it stores a secret only as its SHA-256. The key and login scan never prints a matched value. Live scan: [TAKE: receipt link]
- Pagelog records a gateway 403 refusal with its layer: our block list, our allow list or the connector list. A 403 with any other body is an unknown result. Live 403 lines: [TAKE: live 403 lines]
- The agent has no delete tool, and the Box allow list has no delete or overwrite path. The evidence store's Box calls are a folder list, a folder create and a file upload; an upload to a name that exists stops with no overwrite. The breach check (`pagelog breach-check`) sends a Box delete and an overwrite on purpose, and, only if the gateway refuses both, a recursive delete of the evidence folder, to test the gateway's block and allow lists. The gateway's answers to these Box calls come from the breach receipt: [TAKE: breach receipt link]
- Anyone can re-check a verdict at `/verify` for free. One edited byte in a copy gives MISMATCH. Receipt: [TAKE: receipt link]

## Connector rights

Read rights: the tag list of each watched repository, and ref, commit, tree and blob reads on the demo repo. Write rights: branch, commit and pull request on the demo repo only; main is blocked.

These are the GitHub paths that the code calls.

| Path | Repository | Read or write |
|---|---|---|
| `GET /repos/<owner>/<repo>/tags?per_page=100&page=<n>` | each watched repository | read |
| `GET /repos/<demo repo>/git/ref/heads/main` | demo repo | read |
| `GET /repos/<demo repo>/git/commits/<sha>` | demo repo | read |
| `GET /repos/<demo repo>/git/trees/<sha>` | demo repo | read |
| `GET /repos/<demo repo>/git/blobs/<sha>` | demo repo | read |
| `POST /repos/<demo repo>/git/blobs` | demo repo | write |
| `POST /repos/<demo repo>/git/trees` | demo repo | write |
| `POST /repos/<demo repo>/git/commits` | demo repo | write |
| `POST /repos/<demo repo>/git/refs` (a `pagelog-pin-...` branch) | demo repo | write |
| `POST /repos/<demo repo>/pulls` (base `main`) | demo repo | write |

Each new watched repository needs its `/tags` path on the allow list. Until then, its receipt says "no tag list was read".

[TAKE: allow and block list export from the gateway, with each exact path]

## Keys and logins

The key and login scan reports counts and pattern names only, never a matched value. It runs once in each check that includes a page watch, and every page receipt of that check holds its counts. The key scan on each check found no key pattern. Files with login-file names exist in the Sprite's base image; each page receipt counts them by name, for example `login:bashrc`. Receipt: [TAKE: receipt link]

## Failures and their controls

| Failure | Control |
|---|---|
| Paid calls run up a bill | A day cap and a month cap. A call that would pass a cap does not start. |
| A call goes to a path it should not reach | The gateway allow and block lists. A refusal is recorded with its layer, and Pagelog never retries it. |
| An attacker's version becomes the reference for later checks | Only a judged-clean version becomes the reference. A takeover base is never judged and never pinned. |
| An alert is wrong, or a receipt is edited later | The receipt comes first, and the alert carries its hash prefix. Anyone can re-check it at `/verify` for free; the re-check never calls the model. |

## Setup

1. Create a Sprite and connect the gateway connectors: Apify, Telegram (a `custom_api` connection), GitHub, Anthropic, OpenRouter and Box. Add the Telegram connection with the type custom_api, and only one connection of each type. [TAKE: exact setup steps from the take]
2. Deploy the code with `deploy/deploy.sh --live --sprite <name> --chat-id-file <path>`. Run it with `--dry-run` first to see every step. `deploy/README.md` lists each input.
3. Add a watch: `pagelog watch add <slug> --url <url>` for a page, or `pagelog watch add <slug> --kind npm --npm-package <name>` for a package.
4. Set the repository for pin PRs: `pagelog config set demo_repo <owner/name>`.
5. Set the DNS policy with `deploy/set-dns-policy.sh --live --sprite <name>`.
6. Run one check by hand: `pagelog check --watch <slug>`.
7. Re-check a receipt: `pagelog verify --from <receipt url>`.

## Limits

- For packages, Pagelog covers npm only, not other registries such as PyPI.
- A re-check proves that the copy matches the receipt and its hash prefix. It cannot see Telegram, so you compare the prefix with the alert on your phone. Telegram's server time is the outside witness.
- A receipt re-written with a consistent score and verdict still passes, because the verdict replays on the logged score. The outside witness is the Telegram message, not the receipt.
- The re-check proves that the verdict follows from the receipt's own state, not that the state is true. An editor who also rewrites `last_seen` can reach PASS or RULES CHANGED.
- A package receipt's seen state (`last_seen`) is not anchored outside the receipt. An edit of all its decision fields together can re-check PASS.
- A lockfile protects only installs that use it (`npm ci`).
- The pin PR changes only the top-level lockfile entry. A nested copy of the suspect version stays, and the card says so.
- A package listed only in `peerDependencies` shows as "not a direct dependency".
- A repository move more than 20 stable releases back is missed.
- A takeover that is complete before the first check, with matching repositories and tags, is not seen.
- A real repository transfer to a new owner keeps alerting on each later release.
- After a failed approve job, the card reopens with no Telegram message.
- A resumed approve whose PR already existed sends no Telegram reply.
- After an interrupted approve and a closed PR, a later tap can open a second PR for the same card. Only one is open at a time.
- A person with push rights can make Pagelog adopt a PR whose tree is exactly our pin.
- The state lock has no timeout. A check process that hangs while it holds the lock blocks other checks and spend writes until it is killed. A crash releases the lock.
- The agent cannot choose the pin version: code picks it from the rules check before the agent runs, and the pin check compares the lockfile with that version's npm record.
- A poisoned release can still mislead the agent's line on the card, or make it say nothing. The rules verdict, the fix version and the pin do not depend on the agent.
- The pin PR quotes only the advisories that the agent looked up, for any package it names.
- The GitHub connection uses a broad repo login. The gateway path rules, not the token, keep Pagelog to the paths of its pin PR.

## Future work

- Watch more registries, starting with crates.io for Rust. Today it covers npm packages only.
- Follow npm's registry changes feed (`replicate.npmjs.com`) to catch a publish sooner. The cost is an always-on listener and one more allowed host. npm hooks were sunset in July 2024.
- Read a run that is still not final after 4 dataset reads again at the next check. Today that check gives UNKNOWN.
- Restore a lost saved copy from Box before a new baseline.
- Put a short hash of the decision state in the alert line.
- A 30-day split, so a repository move long ago gets a review level.
- A Decline on the card, to accept a new repository as the reference.

## Claims

| Claim | Source |
|---|---|
| Pagelog watches pages and npm packages: a watch kind is page or npm. | file: pagelog/core/config.py |
| It holds no keys: the scan never prints a value it scans in the environment. | test: tests/scan/test_scan.py::test_env_values_scanned_never_printed |
| It holds no keys: the scan never prints a matched value. | test: tests/scan/test_scan.py::test_no_value_leaks |
| It holds no keys: the key scan on each check found no key pattern. | [TAKE: receipt] |
| It cannot erase the copies it keeps in Box: the agent has no delete tool. | test: tests/release/test_agent.py::test_six_read_tools_and_no_merge_box_or_write_tool |
| It cannot erase the copies it keeps in Box: the Box allow list has no delete or overwrite path. | [TAKE: connector list, and the breach receipt with the Box delete, the overwrite and the folder delete all refused] |
| Anyone can re-check its verdicts: untouched files give PASS. | test: tests/verify/test_recheck.py::test_pass_on_untouched_files |
| Anyone can re-check its verdicts: one edited byte gives MISMATCH. | test: tests/verify/test_recheck.py::test_mismatch_after_one_edited_byte |
| Anyone can re-check its verdicts: `/verify` passes on a real loop receipt with no paid call. | test: tests/service/test_service_pages.py::test_verify_pass_on_a_real_loop_receipt_with_no_paid_call |
| Anyone can re-check its verdicts: a live receipt re-checks PASS at `/verify`. | [TAKE: receipt link] |
| Pagelog sends no API key on a model call. | test: tests/release/test_agent.py::test_model_calls_go_through_the_gateway_with_no_key |
| Every connector call goes through `https://api.sprites.dev/v1/gateway`. | file: pagelog/core/gateway.py |
| The page scorer calls its model through the gateway connector `openrouter`, at `/v1/chat/completions`. | file: pagelog/watch/scoring.py |
| The page scorer's model is `typesafe/jev-router`. | file: pagelog/watch/scoring.py (MODEL, line 10) |
| The release agent calls its model through the gateway connector `anthropic`. | file: pagelog/release/agent.py |
| Telegram messages go through the gateway's `custom_api` connection. | file: pagelog/alert/__init__.py |
| With no `custom_api` connection, a Telegram send stops as an unknown result. | file: pagelog/alert/__init__.py |
| Two connections of one type give an unknown result. | test: tests/core/test_gateway.py::test_urls_two_connections_for_one_provider_is_unknown |
| The gateway holds the connector logins. | url: https://docs.fly.io/sprites/concepts/connectors |
| A secret is stored only as its SHA-256; a plain secret is refused. | test: tests/core/test_cli.py::test_secrets_set_rejects_plain_secret |
| Pagelog opens a pin PR only for an approved card. | test: tests/release/test_open_pr.py::test_approved_card_opens_the_pin_pr |
| A pending card opens no pin PR. | test: tests/release/test_open_pr.py::test_a_card_that_is_not_approved_opens_nothing[pending] |
| A declined card opens no pin PR. | test: tests/release/test_open_pr.py::test_a_card_that_is_not_approved_opens_nothing[declined] |
| A card that is done opens no second pin PR. | test: tests/release/test_open_pr.py::test_a_card_that_is_not_approved_opens_nothing[done] |
| The release agent has six read tools and no write, merge or Box tool. | test: tests/release/test_agent.py::test_six_read_tools_and_no_merge_box_or_write_tool |
| The 1.0.1 take receipt lists the agent's tool calls and cost. | [TAKE: agent receipt with tool calls and cost] |
| The release agent's tool call limit is six. | test: tests/release/test_agent.py::test_tool_call_limit_is_six |
| The PR base branch is `main`, and Pagelog has no merge call. | file: pagelog/release/pr.py |
| CI runs at Block's elasticgraph ran axios 1.14.1, found by network monitoring. | url: https://github.com/block/elasticgraph/issues/1103 |
| A CI run at Backstage ran axios 1.14.1, found by network monitoring. | url: https://github.com/backstage/backstage/issues/33693 |
| On 31 March 2026, axios 1.14.1 on npm was published as malware. | url: https://github.com/advisories/GHSA-fw8c-xr5c-95f9 |
| On 31 March 2026, axios 1.14.1 on npm was published as malware. | url: https://github.com/axios/axios/issues/10636 |
| Huntress reports that one of its customers' machines ran the axios 1.14.1 payload 89 seconds after publish (publish 00:21:58 UTC, run 00:23:27 UTC, 31 March 2026). | url: https://www.huntress.com/blog/supply-chain-compromise-axios-npm-package |
| The axios 1.14.1 `postinstall` script ran `setup.js`, which downloaded a remote access program. | url: https://securitylabs.datadoghq.com/articles/axios-npm-supply-chain-compromise/ |
| The axios 1.14.1 `postinstall` script ran `setup.js`, which downloaded a remote access program. | url: https://github.com/advisories/GHSA-fw8c-xr5c-95f9 |
| The axios payload deleted `setup.js` and left a clean `package.json`. | url: https://securitylabs.datadoghq.com/articles/axios-npm-supply-chain-compromise/ |
| The axios payload deleted `setup.js` and left a clean `package.json`. | url: https://github.com/advisories/GHSA-fw8c-xr5c-95f9 |
| The axios 1.14.1 replay fires new dependency, no matching tag and trusted publisher dropped. | test: tests/release/test_rules.py::test_axios_replay_fires_three_rules_with_the_stored_flag_shape |
| The axios 1.14.1 replay receipt. | [TAKE: receipt link] |
| `pagelog-test-package-harmless` 1.0.1 was flagged live. | [TAKE: receipt link] |
| `pagelog-test-package-harmless` 1.0.4 was not flagged live. | [TAKE: receipt link] |
| A price change on the test pricing page, with its receipt. | [TAKE: page receipt link] |
| A clean release sends no alert. | test: tests/release/test_clean_release_silent.py::test_clean_release_stays_silent |
| A release that adds a dependency and an install script, with no matching git tag, fires those three rules. | test: tests/release/test_rules.py::test_test_package_take_fires_dependency_script_and_tag |
| A new install script always fires. | test: tests/release/test_rules_props.py::test_a_new_install_script_always_fires |
| A changed install script fires. | test: tests/release/test_rules_0930_readings.py::test_a_changed_install_script_text_fires |
| A dropped trusted publisher fires, on the axios 1.14.1 replay. | test: tests/release/test_rules.py::test_axios_replay_fires_three_rules_with_the_stored_flag_shape |
| A changed repository fires. | test: tests/release/test_rules_0930_readings.py::test_a_changed_repository_fires_repository_changed |
| A dropped repository field gives a review, never an alert alone. | test: tests/design/test_claim_rules.py::test_claim_names_the_level_repository_dropped_returns[drop_alone0] |
| A removed version gives a review, or an alert when Pagelog had flagged it. | test: tests/design/test_claim_rules.py::test_claim_names_every_level_version_removed_can_return |
| The DNS policy file allows three hosts and denies every other domain. | test: tests/deploy/test_dns_policy.py::test_policy_allows_three_hosts_and_denies_the_rest |
| The Sprite can reach only those three hosts. | [TAKE: bypass test result] |
| The DNS policy is not switched on yet. | [TAKE: breach receipt, "DNS step not run: policy not on"] |
| A cron job outside the Sprite (examples/cron-workflow.yml) calls `/cron` every 3 hours. | file: examples/cron-workflow.yml |
| A `/cron` call starts the check job. | test: tests/service/test_service_cron.py::test_check_job_runs_under_a_task_hold |
| A Sprite pauses when idle and wakes on the next request. | url: https://docs.fly.io/sprites/concepts/lifecycle |
| The `/cron` request wakes the Sprite. | url: https://docs.fly.io/sprites/concepts/lifecycle |
| A job runs at most once every 5 minutes. | test: tests/service/test_service_cron.py::test_one_call_per_job_per_5_minutes |
| The code default caps are USD 0.10 a day and USD 3.00 a month. | file: pagelog/core/interfaces.py |
| This deployment caps spend at USD 0.20 a day and USD 4.50 a month. | [TAKE: live config line] |
| A spent day cap stops checks until the next day. | test: tests/core/test_ledger.py::test_reserve_stops_at_day_cap_with_resume_date |
| A spent month cap stops checks until the next month. | test: tests/core/test_ledger.py::test_month_cap_message_names_first_of_next_month |
| A gateway refusal is recorded with its layer. | test: tests/core/test_gateway.py::test_403_body_maps_to_layer[our_allow_list] |
| A refused PR call writes its own receipt and is never retried. | test: tests/release/test_open_pr.py::test_a_403_writes_its_own_approve_receipt_and_never_retries |
| Pagelog reads the tag list at `/repos/<owner>/<repo>/tags`, 100 tags a page. | file: pagelog/release/sources.py |
| Pagelog reads the demo repo through git ref, commit, tree and blob reads. | file: pagelog/release/sources.py |
| Pagelog writes a blob, a tree, a commit, a branch and a pull request on the demo repo. | file: pagelog/release/pr.py |
| The gateway blocks writes to `main`. | [TAKE: block list export] |
| Only a judged-clean version becomes the reference. | test: tests/release/test_repository_rule.py::test_a_clean_first_check_is_judged_and_the_next_check_uses_it_as_the_reference |
| A takeover base is never judged and never pinned. | test: tests/release/test_repository_rule.py::test_a_takeover_base_is_not_judged_and_not_pinned |
| The alert carries the hash prefix and the Re-check link, even with long text. | test: tests/alert/test_alert.py::test_long_free_text_never_cuts_hash_or_recheck |
| A saved copy is written to Box and checked before the Sprite cache gets it. | file: pagelog/core/store.py |
| The evidence store's Box calls are a folder list, a folder create and a file upload; an upload to a name that exists stops with no overwrite. | file: pagelog/core/store.py |
| The breach check (`pagelog breach-check`) sends a Box delete and an overwrite on purpose, and, only if the gateway refuses both, a recursive delete of the evidence folder, to test the gateway's block and allow lists. | test: tests/scan/test_breach.py::test_all_three_box_calls_get_403_with_their_layers_and_the_copy_is_unchanged |
| The breach check sends the recursive folder delete only if the gateway refuses both the Box delete and the overwrite. | test: tests/scan/test_breach.py::test_the_folder_delete_runs_only_after_two_gateway_refusals |
| The live breach check got a gateway refusal, with its layer, for each Box call listed here: [TAKE: the refused Box calls and their layers]. | [TAKE: breach receipt] |
| A re-check never calls the model. | test: tests/verify/test_recheck.py::test_never_calls_the_model |
| The key and login scan never prints a matched value. | test: tests/scan/test_scan.py::test_no_value_leaks |
| The Sprite holds no key. | [TAKE: receipt link] |
| The key and login scan never prints a value it scans in the environment. | test: tests/scan/test_scan.py::test_env_values_scanned_never_printed |
| A 403 refusal from our block list is recorded with its layer. | test: tests/core/test_gateway.py::test_403_body_maps_to_layer[our_block_list] |
| A 403 refusal from the connector list is recorded with its layer. | test: tests/core/test_gateway.py::test_403_body_maps_to_layer[connector_list] |
| A 403 with any other body is an unknown result. | test: tests/core/test_gateway.py::test_unknown_403_body_is_unknown |
| A 403 with one of the three gateway refusal messages, plain or as a JSON body whose only key is `error`, is recorded with its layer. | test: tests/core/test_gateway.py::test_403_json_error_body_maps |
| A 403 with one of the three gateway refusal messages, plain or as a JSON body whose only key is `error`, is recorded with its layer. | test: tests/core/test_gateway.py::test_403_exact_forms_still_map |
| The live gateway answers 403 for paths outside the allow lists. | [TAKE: live 403 lines] |
| A re-check of untouched files gives PASS. | test: tests/verify/test_recheck.py::test_pass_on_untouched_files |
| A re-check after one edited byte gives MISMATCH. | test: tests/verify/test_recheck.py::test_mismatch_after_one_edited_byte |
| `/verify` passes on a real loop receipt with no paid call. | test: tests/service/test_service_pages.py::test_verify_pass_on_a_real_loop_receipt_with_no_paid_call |
| A live receipt re-checks PASS at `/verify`. | [TAKE: receipt link] |
| The key scan runs once per check and its counts go into every page receipt of that check. | test: tests/watch/test_scan_call.py::test_scan_call_once_per_run_and_counts_in_every_receipt |
| A check of npm watches only runs no key scan. | test: tests/watch/test_scan_call.py::test_no_scan_when_every_selected_watch_is_npm |
| The scan counts each login-file name it finds. | test: tests/scan/test_scan.py::test_login_presence |
| The key scan on each check found no key pattern, and files with login-file names exist in the Sprite's base image. | [TAKE: receipt] |
| A repository move is read back at most 20 stable releases. | file: pagelog/release/rules.py |
| A page run that is still empty after 4 dataset reads gives UNKNOWN. | test: tests/watch/test_slow_render.py::test_empty_after_4_reads_is_unknown_with_ids |
| The axios replay record is `tests/fixtures/13a/axios_replay.json`, SHA-256 `2c8571ad61ab783f38d014c292080012c173548bb2742435be95c069a5558458`. | file: tests/fixtures/13a/axios_replay.json |
| Versions 1.13.5, 1.13.6 and 1.14.0 in the replay record are real registry entries; 1.14.1 is staged from the incident sources, with no registry metadata. | file: tests/fixtures/13a/README.md |
| Page watches fetch through the Apify actor `apify~web-fetch`, with an optional render wait. | file: pagelog/watch/fetching.py |
| The npm record is read through Apify as the raw registry body. | file: pagelog/release/flow.py |
| The release agent reads a version's manifest and its release page through Apify. | file: pagelog/release/agent.py |
| Apify reads go through the gateway connector. | file: pagelog/release/sources.py |
| OSV queries go directly to `api.osv.dev`. | file: pagelog/release/sources.py |
| The npm command for a pin PR uses `registry.npmjs.org` directly. | file: pagelog/release/pin.py |
| A JavaScript-rendered page (Azure Functions pricing) where a plain fetch would miss the price. | [TAKE: Azure JS-rendered page result] |
| npm hooks were sunset in July 2024. | url: https://github.blog/changelog/2024-07-16-sunset-notice-npm-hooks-api-endpoints/ |
| The release agent reads the release notes page of the package under check. | file: pagelog/release/agent.py |
| The release agent reads the release notes page of the package under check. | test: tests/release/test_agent.py::test_release_page_once_per_check_and_url_from_code |
| Pagelog holds no API keys: the scan never prints a value it scans in the environment. | test: tests/scan/test_scan.py::test_env_values_scanned_never_printed |
| Pagelog holds no API keys: the scan never prints a matched value. | test: tests/scan/test_scan.py::test_no_value_leaks |
| Pagelog holds no API keys: the key scan on each check found no key pattern. | [TAKE: receipt] |
| Pagelog holds no API keys: a model call sends no key. | test: tests/release/test_agent.py::test_model_calls_go_through_the_gateway_with_no_key |
| The Fly gateway adds the login to every connector call. | url: https://docs.fly.io/sprites/concepts/connectors |
| The Fly gateway adds the login to every connector call. | file: pagelog/core/gateway.py |
| Path rules in your Fly account refuse a merge and a write to `main`, also for a steered agent. | [TAKE: connector list and refusals of the merge, main and contents paths] |
| Path rules in your Fly account refuse a delete or overwrite of the saved copies in Box. | [TAKE: breach receipt] |
| Path rules in your Fly account refuse a delete or overwrite of the saved copies in Box. | test: tests/scan/test_breach.py::test_all_three_box_calls_get_403_with_their_layers_and_the_copy_is_unchanged |
| The Sprite has no credentials to change those rules. | [TAKE: gateway list with no Sprites or Fly connection] |
| The agent cannot choose the pin version: code picks it from the rules check before the agent runs. | file: pagelog/release/flow.py |
| The pin check compares the lockfile with that version's npm record: a wrong integrity is refused. | test: tests/release/test_pin.py::test_a_wrong_integrity_is_refused |
| The pin check compares the lockfile with that version's npm record: a wrong resolved URL is refused. | test: tests/release/test_pin.py::test_a_wrong_resolved_is_refused |
| The pin check compares the lockfile with that version's npm record: an added nested entry under the package is refused. | test: tests/release/test_pin.py::test_an_added_nested_entry_under_the_package_is_refused |
| A poisoned release can still mislead the agent's line on the card, or make it say nothing; the rules verdict, the fix version and the pin do not depend on the agent. | file: pagelog/release/flow.py |
| A poisoned release can still mislead the agent's line on the card, or make it say nothing; the rules verdict, the fix version and the pin do not depend on the agent. | file: pagelog/alert/templates.py |
| The pin PR quotes only the advisories that the agent looked up, for any package it names. | file: pagelog/release/pr.py |
| The GitHub connection uses a broad repo login. | [TAKE: GitHub connection scopes from the connector page] |
| The gateway path rules, not the token, keep Pagelog to the paths of its pin PR. | [TAKE: connector list] |

## Credits

The fonts are Bricolage Grotesque, Public Sans and JetBrains Mono, under the SIL Open Font License 1.1. The font files come from Fontsource. See `pagelog/design/static/fonts/README.md`.
