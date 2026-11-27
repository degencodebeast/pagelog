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

parse_args redeploy "$@"
sync_code
uv_sync
echo
echo "redeploy: done ($MODE). Steps: $STEP."
