#!/usr/bin/env bash
# First deploy to the product Sprite. Run once, with the builder's logged yes.
# Free checks only: no `pagelog check`, no paid call.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

usage() {
  cat <<'EOF'
Usage: deploy/deploy.sh (--dry-run | --live) --sprite <name> --chat-id-file <path>
  --dry-run        print every step; run nothing on the Sprite; write only to a temp folder
  --live           really run (needs the builder's logged yes)
  --chat-id-file   private file with the Telegram chat id (plain text, or JSON with
                   "telegram_chat_id"); piped to the Sprite, never printed or logged
Env (inputs the builder fills):
  DEMO_PRICING_URL         https URL of the controlled test page (/demo/pricing)
  OPENROUTER_PRICING_URL   https URL of the OpenRouter pricing page
  AZURE_SECTION_START, AZURE_SECTION_END   optional section markers for the Azure page
  SPRITE_ORG (optional), PAGELOG_REMOTE_CODE_DIR (default /home/sprite/pagelog-src)
  PAGELOG_IDLE_WAIT (seconds before the wake check, default 90)
EOF
}

parse_args deploy "$@"
[ -n "$CHAT_ID_FILE" ] || die "--chat-id-file <path> is required"
[ -r "$CHAT_ID_FILE" ] || die "chat id file not readable"

MISSING=()
url_input() {  # url_input VAR: check an https URL; in a dry run mark an unset one
  local v="${!1:-}"
  if [ -z "$v" ]; then
    [ "$MODE" = live ] && die "input $1 is not set"
    MISSING+=("$1"); printf -v "$1" '<INPUT:%s>' "$1"; return 0
  fi
  [[ "$v" =~ ^https://[^[:space:]]+$ ]] || die "input $1 must be an https URL"
}

chat_id() {  # write the chat id to stdout for a pipe only; exit 1 with no value on a bad file
  python3 -I -c '
import json, re, sys
t = open(sys.argv[1]).read().strip()
try:
    d = json.loads(t)
except ValueError:
    d = t
if isinstance(d, dict):
    d = d.get("telegram_chat_id", d.get("chat_id", ""))
v = str(d).strip()
if not re.fullmatch(r"-?[0-9]{1,20}", v):
    sys.exit("chat id file: no chat id found (value not printed)")
sys.stdout.write(v + "\n")' "$CHAT_ID_FILE"
}

# Check every input before the first remote step.
url_input DEMO_PRICING_URL
url_input OPENROUTER_PRICING_URL
chat_id > /dev/null
echo "inputs checked: chat id file holds a chat id (value not printed)"

# ---- 1. Node and npm
step "Node and npm on the Sprite: check, install only if missing, record versions"
remote 'if command -v node >/dev/null && command -v npm >/dev/null; then
  echo "node $(node --version), npm $(npm --version) (already present)"
else
  echo "node or npm missing: installing with apt"
  sudo apt-get update -qq && sudo apt-get install -y -qq nodejs npm
  echo "node $(node --version), npm $(npm --version) (installed)"
fi'

# ---- 2, 3. Code and dependencies
sync_code
uv_sync

# ---- 4. Connectors
step "GET /v1/gateway/list: exactly one connection per provider (prints providers and counts only)"
remote_expect "gateway/list: PASS" "$(in_code 'uv run --no-sync python deploy/remote_checks.py gateway')"

# ---- 5. secrets.toml
step "create secrets.toml (empty, mode 600; kept if it exists)"
remote "set -e; umask 077; mkdir -p $DATA_DIR; f=$DATA_DIR/secrets.toml
if [ -e \"\$f\" ]; then echo 'secrets.toml exists: kept'; else : > \"\$f\"; echo 'secrets.toml created'; fi
chmod 600 \"\$f\""

# ---- 6. Watches (spec G8: 4 pages, axios, the test package; every 6 hours is the cron's job)
step "write the G8 watches to config.toml through pagelog config set (URL inputs on stdin, never printed)"
TEST_PKG="pagelog-test-package-harmless"
SETS=(
  watch.demo-pricing.kind page
  watch.hacksgiving.kind page
  watch.hacksgiving.url "https://fly.io/hacksgiving"
  watch.azure-functions.kind page
  watch.azure-functions.url "https://azure.microsoft.com/en-us/pricing/details/functions/"
  watch.azure-functions.render_wait_ms 3000
  watch.azure-functions.region_note "region: not marked; prices match us-east"
  watch.openrouter-pricing.kind page
  watch.axios.kind npm
  watch.axios.npm_package axios
  "watch.$TEST_PKG.kind" npm
  "watch.$TEST_PKG.npm_package" "$TEST_PKG"
)
[ -z "${AZURE_SECTION_START:-}" ] || SETS+=(watch.azure-functions.section_start "$AZURE_SECTION_START")
[ -z "${AZURE_SECTION_END:-}" ] || SETS+=(watch.azure-functions.section_end "$AZURE_SECTION_END")
cmds=""
for ((i = 0; i < ${#SETS[@]}; i += 2)); do
  cmds+="uv run --no-sync pagelog config set $(printf '%q %q' "${SETS[i]}" "${SETS[i+1]}"); "
done
remote "$(in_code "$cmds")"
# `config set <key> --stdin` reads one line (added by ticket 05d; this branch merges after it).
# One sprite exec per value, so no command can read another value's line.
printf '%s\n' "$DEMO_PRICING_URL" | remote_stdin "<DEMO_PRICING_URL>" \
  "$(in_code 'uv run --no-sync pagelog config set watch.demo-pricing.url --stdin')"
printf '%s\n' "$OPENROUTER_PRICING_URL" | remote_stdin "<OPENROUTER_PRICING_URL>" \
  "$(in_code 'uv run --no-sync pagelog config set watch.openrouter-pricing.url --stdin')"

# ---- 7. Chat id
step "write chat_id to config.toml: piped from the private file, never printed, logged or on a command line"
CHAT_CMD="$(in_code 'uv run --no-sync pagelog config set chat_id --stdin')"
if [ "$MODE" = live ]; then
  chat_id | remote_stdin "<chat id from --chat-id-file>" "$CHAT_CMD"
else
  remote_stdin "<chat id from --chat-id-file>" "$CHAT_CMD" < /dev/null
fi

# ---- 8. Free check of the config
step "free check: core.config.load() (watch slugs and 'chat id set: yes' only)"
remote_expect "chat id set: yes" "$(in_code 'uv run --no-sync python deploy/remote_checks.py config')"

# ---- 9. Sleep and wake
WAIT="${PAGELOG_IDLE_WAIT:-90}"
[[ "$WAIT" =~ ^[0-9]+$ ]] || die "PAGELOG_IDLE_WAIT must be whole seconds"
step "sleep and wake: no Task holds the Sprite; it pauses when idle and wakes on the next command"
remote_expect "tasks: none" 't="$(curl -sf --unix-socket /.sprite/api.sock http://sprite/v1/tasks)" || { echo "tasks: call failed"; exit 1; }
if [ "$(printf %s "$t" | tr -d "[:space:]")" = "{\"tasks\":[]}" ]; then echo "tasks: none"; else echo "tasks: not empty (a Task holds the Sprite)"; exit 1; fi'
show sleep "$WAIT"
show sprite list --prefix "$SPRITE"
echo "    (prints only the name and a running, warm or cold word, never the URL)"
if [ "$MODE" = live ]; then
  sleep "$WAIT"
  sprite list ${SPRITE_ORG:+-o "$SPRITE_ORG"} --prefix "$SPRITE" \
    | awk -v n="$SPRITE" 'index($0, n) { s = ""; l = tolower($0)
        if (l ~ /running/) s = s " running"; if (l ~ /warm/) s = s " warm"; if (l ~ /cold/) s = s " cold"
        print "  " n ":" (s == "" ? " state not shown" : s) }'
fi
t0=$(date +%s)
remote_expect "awake:" 'echo "awake: $(date -u +%Y-%m-%dT%H:%M:%SZ)"'
[ "$MODE" = dry-run ] || echo "  wake plus one command: $(( $(date +%s) - t0 )) s"

# ---- 10. Watch list
step "pagelog watch list (no chat id; skipped as 'not built yet' until the router has it)"
WL_CMD="$(in_code 'uv run --no-sync python deploy/remote_checks.py watch-list')"
show sprite exec "${SP[@]}" -- bash -lc "$WL_CMD"
echo '    (decided from the text first: "not built yet" is reported; FAIL, a traceback, no output or an error exit stops)'
if [ "$MODE" = live ]; then
  rc=0; out="$(sprite exec "${SP[@]}" -- bash -lc "$WL_CMD" 2>&1)" || rc=$?
  echo "$out"
  if grep -qF "not built yet" <<<"$out"; then
    echo "  watch list: not built yet; run this step again after the router wiring lands"
  elif [ "$rc" != 0 ] || [ -z "$out" ] || grep -qE "FAIL|Traceback" <<<"$out"; then
    die "pagelog watch list failed"
  fi
fi

echo
echo "deploy: done ($MODE). Steps: $STEP."
if [ ${#MISSING[@]} -gt 0 ]; then echo "Inputs the builder must fill before --live: ${MISSING[*]}"; fi
