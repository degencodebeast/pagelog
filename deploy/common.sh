# Shared by deploy.sh and redeploy.sh. Source it; do not run it.
# No secret, chat id, connection id or Sprite URL lives here: all inputs come
# from arguments or the environment.
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(git -C "$DEPLOY_DIR" rev-parse --show-toplevel)"
# Sprite paths (spec G2): data under /home/sprite/pagelog, code in its own folder,
# so a code sync can never touch config.toml, secrets.toml, cache/, ledger.jsonl or cards/.
DATA_DIR="/home/sprite/pagelog"
CODE_DIR="${PAGELOG_REMOTE_CODE_DIR:-/home/sprite/pagelog-src}"

MODE=""          # dry-run | live
SPRITE=""
CHAT_ID_FILE=""
STEP=0
SP=()            # sprite CLI target flags
WORK=""

die() { echo "STOP: $*" >&2; exit 1; }
step() { STEP=$((STEP + 1)); echo; echo "== step $STEP: $*"; }

parse_args() {  # $1 = "deploy" or "redeploy", then the script's arguments
  local kind="$1"; shift
  while [ $# -gt 0 ]; do
    case "$1" in
      --dry-run) MODE="${MODE:+both}"; MODE="${MODE:-dry-run}"; shift ;;
      --live) MODE="${MODE:+both}"; MODE="${MODE:-live}"; shift ;;
      --sprite) SPRITE="${2:?--sprite needs a name}"; shift 2 ;;
      --chat-id-file)
        [ "$kind" = deploy ] || die "--chat-id-file is for deploy.sh only"
        CHAT_ID_FILE="${2:?--chat-id-file needs a path}"; shift 2 ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; die "unknown argument: $1" ;;
    esac
  done
  case "$MODE" in
    dry-run|live) ;;
    both) die "give --dry-run or --live, not both" ;;
    *) usage >&2; die "refusing to run: give --dry-run, or --live for a real run" ;;
  esac
  [ -n "$SPRITE" ] || die "--sprite <name> is required"
  [[ "$SPRITE" =~ ^[a-z0-9-]+$ ]] || die "--sprite: use a-z, 0-9 and - only"
  SP=(-s "$SPRITE")
  if [ -n "${SPRITE_ORG:-}" ]; then SP=(-o "$SPRITE_ORG" "${SP[@]}"); fi
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/pagelog-$kind.XXXXXX")"
  if [ "$MODE" = live ]; then
    command -v sprite >/dev/null || die "the sprite CLI is not on PATH"
    trap 'rm -rf "$WORK"' EXIT
  fi
  echo "pagelog $kind: mode $MODE; sprite $SPRITE; code dir $CODE_DIR; temp folder $WORK"
  echo "Rule: stop on the first error; no retry after a 403 or an unknown result."
}

show() {  # print a command as one line, shell-quoted
  local out="" a
  for a in "$@"; do out+="$(printf '%q' "$a") "; done
  echo "  \$ ${out% }" | tee -a "$WORK/plan.txt"
}

remote() {  # remote "<bash command>": run on the Sprite through sprite exec
  show sprite exec "${SP[@]}" -- bash -lc "$1"
  [ "$MODE" = live ] || return 0
  sprite exec "${SP[@]}" -- bash -lc "$1"
}

remote_stdin() {  # like remote, but the Sprite command reads this script's stdin
  show sprite exec "${SP[@]}" --stdin -- bash -lc "$1"
  [ "$MODE" = live ] || return 0
  sprite exec "${SP[@]}" --stdin -- bash -lc "$1"
}

in_code() { printf 'cd %q && %s' "$CODE_DIR" "$1"; }

sync_code() {
  step "sync code: committed files only (never config.toml, secrets.toml, cache/, ledger.jsonl, cards/)"
  local export="$WORK/export" bad
  mkdir -p "$export"
  git -C "$REPO" archive --format=tar HEAD | tar -x -C "$export"
  bad="$(cd "$export" && find . \( -name config.toml -o -name secrets.toml -o -name ledger.jsonl \
    -o -name tg_seen.jsonl -o -name '.env*' -o -name telegram.json \
    -o \( -type d \( -name cache -o -name cards \) \) \) -print)"
  [ -z "$bad" ] || die "the export holds a data or secret file: $bad"
  (cd "$export" && find . -type f | sort) > "$WORK/sync-files.txt"
  echo "  commit $(git -C "$REPO" rev-parse --short HEAD), $(wc -l < "$WORK/sync-files.txt" | tr -d ' ') files (list: $WORK/sync-files.txt)"
  if [ -n "$(git -C "$REPO" status --porcelain)" ]; then
    echo "  note: uncommitted changes exist; they are not synced"
  fi
  remote "mkdir -p $(printf %q "$CODE_DIR")"
  local rsh="sprite exec ${SP[*]} --stdin --"
  local cmd=(rsync -a --delete
    --exclude=/.venv/ --exclude=__pycache__/ --exclude=.pytest_cache/
    --exclude=config.toml --exclude=secrets.toml --exclude=ledger.jsonl
    --exclude=tg_seen.jsonl --exclude=cache/ --exclude=cards/
    -e "$rsh" "$export/" "env:$CODE_DIR/")
  show "${cmd[@]}"
  [ "$MODE" = live ] || return 0
  "${cmd[@]}"
}

uv_sync() {
  step "uv sync on the Sprite (locked; uv.lock is never changed)"
  remote "$(in_code 'uv --version && uv sync --locked')"
}
