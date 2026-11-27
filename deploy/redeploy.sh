#!/usr/bin/env bash
# Redeploy: code sync plus `uv sync` only. Safe to run again after each merge
# that touches runtime code. Never touches config.toml, secrets.toml or data.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

usage() {
  cat <<'EOF'
Usage: deploy/redeploy.sh (--dry-run | --live) --sprite <name>
  --dry-run   print every step; run nothing on the Sprite; write only to a temp folder
  --live      really run (needs the builder's logged yes)
Env: SPRITE_ORG (optional), PAGELOG_REMOTE_CODE_DIR (default /home/sprite/pagelog-src)
EOF
}

lock_check() {  # Q-11-7: with the DNS policy on, PyPI is denied, so `uv sync` cannot download
  step "uv.lock check: a changed lock needs PyPI, which the DNS policy denies"
  local h
  h="$(git -C "$REPO" show HEAD:uv.lock | shasum -a 256 | cut -d' ' -f1)"
  remote_expect "lock check: ok" "$(in_code "$(cat <<EOF2
h=\$(sha256sum uv.lock 2>/dev/null | cut -d' ' -f1)
if [ "\$h" = "$h" ]; then echo 'lock check: ok (uv.lock unchanged)'
elif ! grep -qs '"domain"' /.sprite/policy/network.json; then echo 'lock check: ok (no DNS policy)'
else echo 'lock check: STOP: uv.lock changed and the DNS policy is on. See deploy/README.md, DNS policy and redeploy.'
fi
EOF2
)")"
}

parse_args redeploy "$@"
lock_check
sync_code
uv_sync
echo
echo "redeploy: done ($MODE). Steps: $STEP."
