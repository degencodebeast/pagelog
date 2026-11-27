#!/usr/bin/env bash
# Set the DNS allowlist in deploy/dns-policy.json on the product Sprite, read it back,
# then prove a denied host gives the `dns` layer and the gateway still works.
# Run --live once, with the builder's logged yes. Free calls only.
# API: POST and GET https://api.sprites.dev/v1/sprites/{name}/policy/network
# (docs.fly.io/sprites/api/network-policy/set-network-policy, .../get-network-policy).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

usage() {
  cat <<'EOF'
Usage: deploy/set-dns-policy.sh (--dry-run | --live) --sprite <name>
  --dry-run   print the exact requests and Sprite steps; send nothing
  --live      really set the policy (needs the builder's logged yes)
Env: SPRITES_TOKEN (live only; never printed), SPRITE_ORG (optional),
     PAGELOG_REMOTE_CODE_DIR (default /home/sprite/pagelog-src)
EOF
}

parse_args dns-policy "$@"
POLICY="$DEPLOY_DIR/dns-policy.json"
API="https://api.sprites.dev/v1/sprites"
if [ "$MODE" = live ]; then
  [ -n "${SPRITES_TOKEN:-}" ] || die "SPRITES_TOKEN is not set"
  command -v curl >/dev/null || die "curl is not on PATH"
  # The token goes to curl in a mode-600 header file, never on a command line.
  ( umask 077; printf 'Authorization: Bearer %s\n' "$SPRITES_TOKEN" > "$WORK/auth" )
fi

rules_equal() {  # rules_equal <file>: the file's rules equal dns-policy.json's rules
  python3 -I -c '
import json, sys
a = json.load(open(sys.argv[1]))["rules"]
b = json.load(open(sys.argv[2]))["rules"]
sys.exit(0 if a == b else 1)' "$1" "$POLICY" 2>/dev/null
}

api() {  # api <METHOD> <out file> [body file]: print the request; in a live run send it once
  local method="$1" out="$2" body="${3:-}" code
  echo "  $method $API/<SPRITE_NAME>/policy/network"
  echo "  Authorization: Bearer <SPRITES_TOKEN>"
  [ -z "$body" ] || { echo "  Content-Type: application/json"; echo "  body:"; sed 's/^/    /' "$body"; }
  [ "$MODE" = live ] || return 0
  local args=(-sS --max-time 30 -o "$out" -w '%{http_code}' -X "$method" -H @"$WORK/auth")
  [ -z "$body" ] || args+=(-H 'Content-Type: application/json' --data-binary @"$body")
  code="$(curl "${args[@]}" "$API/$SPRITE/policy/network")" || die "$method: no answer (unknown result; no retry)"
  echo "  -> HTTP $code"
  case "$code" in
    200) ;;
    403) die "$method: 403 forbidden; no retry. Body: $(head -c 300 "$out")" ;;
    *) die "$method: HTTP $code is an unknown result; no retry. Body: $(head -c 300 "$out")" ;;
  esac
}

step "check deploy/dns-policy.json: valid JSON with a rules list"
python3 -I -c 'import json, sys; r = json.load(open(sys.argv[1]))["rules"]; assert r and all("action" in x and "domain" in x for x in r)' "$POLICY" \
  || die "deploy/dns-policy.json is not a valid rules list"
echo "  $(python3 -I -c 'import json, sys; print(", ".join(f"{x["action"]} {x["domain"]}" for x in json.load(open(sys.argv[1]))["rules"]))' "$POLICY")"

step "before the POST: the synced remote_checks.py has the dns and network-json checks"
remote_expect "gateway|dns|network-json" "$(in_code 'uv run --no-sync python deploy/remote_checks.py usage 2>&1 || true')"

step "before the POST: the gateway works (GET /v1/gateway/list)"
remote_expect "gateway/list: PASS" "$(in_code 'uv run --no-sync python deploy/remote_checks.py gateway')"

step "set the policy (one POST; no retry)"
api POST "$WORK/post.json" "$POLICY"
if [ "$MODE" = live ]; then rules_equal "$WORK/post.json" || die "POST answer rules differ from dns-policy.json (unknown result)"; fi

step "read the policy back through the API"
api GET "$WORK/get.json"
if [ "$MODE" = live ]; then rules_equal "$WORK/get.json" || die "GET rules differ from dns-policy.json (unknown result)"; fi

step "read the policy inside the Sprite (/.sprite/policy/network.json, read-only)"
remote_expect "network.json: PASS" "$(in_code 'uv run --no-sync python deploy/remote_checks.py network-json')"

step "a host outside the list gives layer dns (prints the resolver code; Q-05a-6)"
remote_expect "dns: PASS" "$(in_code 'uv run --no-sync python deploy/remote_checks.py dns')"

step "after the POST: the gateway still works: GET /v1/gateway/list (prints providers and counts only)"
remote_expect "gateway/list: PASS" "$(in_code 'uv run --no-sync python deploy/remote_checks.py gateway')"

echo
echo "set-dns-policy: done ($MODE). Steps: $STEP."
