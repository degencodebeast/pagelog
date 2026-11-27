# Shared by deploy.sh and redeploy.sh. Source it; do not run it.
# No secret, chat id, connection id or Sprite URL lives here: all inputs come
# from arguments or the environment.
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(git -C "$DEPLOY_DIR" rev-parse --show-toplevel)"
TARGET="hack-pagelog"   # the only Sprite these scripts deploy to; another target needs a ticket
# Sprite paths (spec G2): data under /home/sprite/pagelog, code in its own folder,
# so a code sync can never touch config.toml, secrets.toml, cache/, ledger.jsonl or cards/.
DATA_DIR="/home/sprite/pagelog"
CODE_DIR="${PAGELOG_REMOTE_CODE_DIR:-/home/sprite/pagelog-src}"
# The lock that the last good `uv sync` installed (N2). Beside the code folder, so the
# code sync (rsync --delete) never touches it; written only after a good sync.
installed_lock() { printf '%s.installed-uv.lock' "$CODE_DIR"; }
NAME_RE='^[a-z0-9][a-z0-9-]*$'

MODE=""          # dry-run | live
SPRITE=""
CHAT_ID_FILE=""
ONLINE=""        # redeploy --online: networked uv sync, only with no DNS policy on
STEP=0
SP=()            # sprite CLI target flags
WORK=""

die() { echo "STOP: $*" >&2; exit 1; }
step() { STEP=$((STEP + 1)); echo; echo "== step $STEP: $*"; }

check_code_dir() {  # absolute, under /home/sprite/, and never equal to, inside or a parent of DATA_DIR
  CODE_DIR="${CODE_DIR%/}"
  [[ "$CODE_DIR" =~ ^/home/sprite/[A-Za-z0-9._/-]+$ ]] \
    || die "PAGELOG_REMOTE_CODE_DIR must be an absolute path under /home/sprite/"
  case "$CODE_DIR/" in
    */./*|*/../*|*//*) die "PAGELOG_REMOTE_CODE_DIR must not hold '.', '..' or '//'" ;;
  esac
  case "$CODE_DIR/" in
    "$DATA_DIR"/*) die "PAGELOG_REMOTE_CODE_DIR must not be $DATA_DIR or inside it" ;;
  esac
  case "$DATA_DIR/" in
    "$CODE_DIR"/*) die "PAGELOG_REMOTE_CODE_DIR must not be a parent of $DATA_DIR" ;;
  esac
}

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
      --online)
        [ "$kind" = redeploy ] || die "--online is for redeploy.sh only"
        ONLINE=1; shift ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; die "unknown argument: $1" ;;
    esac
  done
  case "$MODE" in
    dry-run|live) ;;
    both) die "give --dry-run or --live, not both" ;;
    *) usage >&2; die "refusing to run: give --dry-run, or --live for a real run" ;;
  esac
  [ -n "$SPRITE" ] || die "--sprite $TARGET is required"
  [ "$SPRITE" = "$TARGET" ] || die "--sprite: only $TARGET is accepted"
  SP=(-s "$SPRITE")
  if [ -n "${SPRITE_ORG:-}" ]; then
    [[ "$SPRITE_ORG" =~ $NAME_RE ]] || die "SPRITE_ORG: use a-z, 0-9 and - only, not starting with -"
    SP=(-o "$SPRITE_ORG" "${SP[@]}")
  fi
  check_code_dir
  if [ "$MODE" = live ]; then command -v sprite >/dev/null || die "the sprite CLI is not on PATH"; fi
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/pagelog-$kind.XXXXXX")"
  trap 'rm -rf "$WORK"' EXIT   # dry runs too: nothing is left behind
  echo "pagelog $kind: mode $MODE; sprite $SPRITE; code dir $CODE_DIR; temp folder $WORK (deleted at exit)"
  echo "Rule: stop on the first error; no retry after a 403 or an unknown result."
}

show() {  # print a command as one line, shell-quoted
  local out="" a
  for a in "$@"; do out+="$(printf '%q' "$a") "; done
  echo "  \$ ${out% }"
}

remote() {  # remote "<bash command>": run on the Sprite through sprite exec
  show sprite exec "${SP[@]}" -- bash -lc "$1"
  [ "$MODE" = live ] || return 0
  sprite exec "${SP[@]}" -- bash -lc "$1"
}

remote_stdin() {  # remote_stdin "<label>" "<bash command>": the command reads this script's stdin
  show sprite exec "${SP[@]}" --stdin -- bash -lc "$2"
  echo "    (stdin: $1)"
  [ "$MODE" = live ] || { cat > /dev/null; return 0; }
  sprite exec "${SP[@]}" --stdin -- bash -lc "$2"
}

remote_expect() {  # remote_expect "<text>" "<bash command>": pass only if the output holds <text>
  # The remote exit code is not documented to come back unchanged, so decide from the text.
  show sprite exec "${SP[@]}" -- bash -lc "$2"
  echo "    (pass only if the output holds: $1)"
  [ "$MODE" = live ] || return 0
  local out
  out="$(sprite exec "${SP[@]}" -- bash -lc "$2" 2>&1)" || { echo "$out"; die "remote step failed"; }
  echo "$out"
  grep -qF -- "$1" <<<"$out" || die "the output does not hold: $1"
}

in_code() { printf 'set -e; cd %q; %s' "$CODE_DIR" "$1"; }

sync_code() {
  step "sync code: committed files only (never config.toml, secrets.toml, cache/, ledger.jsonl, cards/)"
  local export="$WORK/export" bad
  mkdir -p "$export"
  git -C "$REPO" archive --format=tar HEAD | tar -x -C "$export"
  bad="$(cd "$export" && find . \( -name config.toml -o -name secrets.toml -o -name ledger.jsonl \
    -o -name tg_seen.jsonl -o -name '.env*' -o -name telegram.json \
    -o \( -type d \( -name cache -o -name cards \) \) \) -print)"
  [ -z "$bad" ] || die "the export holds a data or secret file: $bad"
  echo "  commit $(git -C "$REPO" rev-parse --short HEAD), $(cd "$export" && find . -type f | wc -l | tr -d ' ') files"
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

uv_sync() {  # uv_sync [--offline]: runtime packages only; uv.lock is never changed (Q-11-7)
  # --locked fails when uv.lock does not match pyproject.toml; --no-dev leaves out pytest and hypothesis.
  # Later Sprite steps use `uv run --no-sync`, because a plain `uv run` would install the dev group.
  # Only a good sync writes the installed-lock marker, so a failed sync keeps the old one (N2).
  step "uv sync on the Sprite (locked, no dev group${1:+, offline: no download}), then the installed-lock marker"
  local cmd out
  cmd="$(in_code "uv --version; uv sync --locked --no-dev${1:+ $1}; cp uv.lock $(printf %q "$(installed_lock)"); echo 'uv sync: PASS'")"
  show sprite exec "${SP[@]}" -- bash -lc "$cmd"
  echo "    (pass only if the output holds: uv sync: PASS)"
  [ "$MODE" = live ] || return 0
  out="$(sprite exec "${SP[@]}" -- bash -lc "$cmd" 2>&1)" || true
  echo "$out"
  grep -qxF 'uv sync: PASS' <<<"$out" || die "uv sync failed after the code sync: the new code is on the Sprite but the venv is the old one. Do not start or restart the service; the installed-lock marker is unchanged, so the next redeploy sees the change. Fix the cause, then redeploy (builder's yes)."
}
