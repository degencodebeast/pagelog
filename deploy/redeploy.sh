#!/usr/bin/env bash
# Redeploy: lock check, code sync, then an offline `uv sync` into the persistent venv.
# Safe to run again after each merge that touches runtime code. Never touches
# config.toml, secrets.toml or data, and never changes the DNS policy.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"

usage() {
  cat <<'EOF'
Usage: deploy/redeploy.sh (--dry-run | --live) --sprite <name> [--online]
  --dry-run   print every step; run nothing on the Sprite; write only to a temp folder
  --live      really run (needs the builder's logged yes)
  --online    networked `uv sync` for a runtime lock change; only when no DNS policy
              is on (a policy lift needs the builder's yes; this script never lifts it)
Env: SPRITE_ORG (optional), PAGELOG_REMOTE_CODE_DIR (default /home/sprite/pagelog-src)
EOF
}

fetch() {  # fetch <remote path> <local file>: copy a small Sprite file to the laptop; absent -> no file
  # Markers and base64, because a login shell may print extra lines and the exit code is not documented.
  local cmd
  cmd="if [ -r $(printf %q "$1") ]; then echo BEGIN; base64 -w0 $(printf %q "$1"); echo; echo END; else echo ABSENT; fi"
  show sprite exec "${SP[@]}" -- bash -lc "$cmd"
  [ "$MODE" = live ] || return 0
  local out
  out="$(sprite exec "${SP[@]}" -- bash -lc "$cmd" 2>&1)" || { echo "$out"; die "remote step failed"; }
  if grep -qx ABSENT <<<"$out"; then return 0; fi
  grep -qx BEGIN <<<"$out" && grep -qx END <<<"$out" \
    || die "could not read $1 from the Sprite: no ABSENT and no BEGIN/END markers (unknown result; no sync)"
  sed -n '/^BEGIN$/,/^END$/p' <<<"$out" | sed '1d;$d' | base64 -d > "$2" \
    || die "could not read $1 from the Sprite (unknown result)"
}

lock_check() {  # Q-11-7: offline `uv sync` cannot download, so no runtime package may change
  step "lock check: runtime packages in uv.lock against the lock the last good uv sync installed"
  git -C "$REPO" show HEAD:uv.lock > "$WORK/new.lock"
  fetch "$(installed_lock)" "$WORK/deployed.lock"
  fetch /.sprite/policy/network.json "$WORK/network.json"
  echo "  \$ python3 -I deploy/lock_runtime.py <installed-lock marker> <HEAD uv.lock> <network.json>"
  if [ "$MODE" != live ]; then echo "    (pass only if the output starts with: lock check: ok)"; return 0; fi
  local msg rc=0
  msg="$(python3 -I "$DEPLOY_DIR/lock_runtime.py" "$WORK/deployed.lock" "$WORK/new.lock" "$WORK/network.json")" || rc=$?
  if [ -n "$ONLINE" ] || [ "$rc" = 0 ]; then echo "  $msg"; fi
  [ -n "$msg" ] || die "lock check: no answer from lock_runtime.py (unknown result; no sync)"
  if [ -n "$ONLINE" ]; then
    local state=0
    python3 -I "$DEPLOY_DIR/lock_runtime.py" policy-on "$WORK/network.json" || state=$?
    case "$state" in
      1) echo "  --online: no DNS policy on; the uv sync may download"; return 0 ;;
      0) die "--online: the DNS policy is on. A short policy lift needs the builder's yes; this script never lifts it." ;;
      *) die "--online: DNS policy state unknown (network.json is empty or not a rules object); no sync" ;;
    esac
  fi
  [ "$rc" = 0 ] || die "${msg#lock check: STOP: }"
}

parse_args redeploy "$@"
lock_check
sync_code
if [ -n "$ONLINE" ]; then uv_sync; else uv_sync --offline; fi
echo
echo "redeploy: done ($MODE). Steps: $STEP."
