#!/usr/bin/env bash
# One-shot migration: back up locally, transfer the bundle over SSH, restore on
# the target host. The remote restore keeps all of volume-restore.sh's safety
# gates (bundle checksum, --confirm, no running containers, empty/--wipe check).
set -euo pipefail
umask 077

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/volume-backup-common.sh
source "$SCRIPT_DIR/lib/volume-backup-common.sh"

TARGET=""
REMOTE_DIR="volume-backups"
SSH_IDENTITY=""
SSH_PORT=""
ENCRYPT_RECIPIENT=""
REMOTE_AGE_IDENTITY=""
OUT_DIR=$DEFAULT_BACKUP_ROOT
declare -a BACKUP_ARGS=(--yes)

usage() {
  cat <<'EOF'
Usage: volume-migrate.sh --target user@host [options]

Runs volume-backup.sh locally, copies the bundle to the target host over SSH,
verifies it there and runs the bundled restore. The target keeps the safety
gates: no running Compose containers, --confirm, non-empty volumes need --wipe.

Options:
  --target USER@HOST        SSH destination (required)
  --remote-dir DIR          directory on the target, relative to $HOME (default: volume-backups)
  --identity FILE           SSH private key
  --ssh-port PORT           SSH port
  --out DIR                 local bundle parent directory
  --only-project NAME       restrict the backup (repeatable)
  --exclude-project NAME    skip a project (repeatable)
  --include-controller      also migrate doco-cd controller state volumes
  --encrypt RECIPIENT       age-encrypt the bundle before transfer
  --remote-age-identity F   age identity file path on the target (with --encrypt)
  -h, --help                show this help

The target needs Docker, root access via sudo, and for --encrypt the age binary.
doco-cd is never started by this script.
EOF
}

while (($#)); do
  case $1 in
    --target) TARGET=${2:?missing value for --target}; shift ;;
    --remote-dir) REMOTE_DIR=${2:?missing value for --remote-dir}; shift ;;
    --identity) SSH_IDENTITY=${2:?missing value for --identity}; shift ;;
    --ssh-port) SSH_PORT=${2:?missing value for --ssh-port}; shift ;;
    --out) OUT_DIR=${2:?missing value for --out}; shift ;;
    --only-project) BACKUP_ARGS+=(--only-project "${2:?missing value}"); shift ;;
    --exclude-project) BACKUP_ARGS+=(--exclude-project "${2:?missing value}"); shift ;;
    --include-controller) BACKUP_ARGS+=(--include-controller) ;;
    --encrypt) ENCRYPT_RECIPIENT=${2:?missing value for --encrypt}; shift ;;
    --remote-age-identity) REMOTE_AGE_IDENTITY=${2:?missing value}; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown argument: $1" ;;
  esac
  shift
done

[[ -n $TARGET ]] || { usage >&2; die "--target is required"; }
[[ $REMOTE_DIR =~ ^[A-Za-z0-9_./~-]+$ ]] || die "unsupported --remote-dir: $REMOTE_DIR"
[[ -n $ENCRYPT_RECIPIENT ]] || [[ -z $REMOTE_AGE_IDENTITY ]] \
  || die "--remote-age-identity only makes sense with --encrypt"

require_cmd ssh
require_cmd rsync
require_root
[[ -n $ENCRYPT_RECIPIENT ]] && require_cmd age

declare -a SSH=(ssh)
declare -a RSYNC_SHELL=(ssh)
if [[ -n $SSH_PORT ]]; then
  SSH+=(-p "$SSH_PORT")
  RSYNC_SHELL+=(-p "$SSH_PORT")
fi
if [[ -n $SSH_IDENTITY ]]; then
  SSH+=(-i "$SSH_IDENTITY")
  RSYNC_SHELL+=(-i "$SSH_IDENTITY")
fi

path_file=$(mktemp)
cleanup() { rm -f -- "$path_file"; }
trap cleanup EXIT

log "step 1/4: local backup"
bash "$SCRIPT_DIR/volume-backup.sh" "${BACKUP_ARGS[@]}" --out "$OUT_DIR" \
  --bundle-path-file "$path_file"
bundle=$(<"$path_file")
[[ -e $bundle ]] || die "backup did not produce a bundle: $bundle"

name=$(basename -- "$bundle")
bundle_id=$name
[[ $bundle_id == *.tar.gz.age ]] && bundle_id=${bundle_id%.tar.gz.age}
log "bundle: $bundle (id: $bundle_id)"

log "step 2/4: preparing $TARGET:$REMOTE_DIR"
"${SSH[@]}" -- "$TARGET" "mkdir -p -- '$REMOTE_DIR'"

remote_bundle="$REMOTE_DIR/$bundle_id"

if [[ -n $ENCRYPT_RECIPIENT ]]; then
  [[ -n $REMOTE_AGE_IDENTITY ]] || die "--remote-age-identity is required with --encrypt"
  log "step 3/4: transferring encrypted bundle and restore tooling"
  "${SSH[@]}" -- "$TARGET" "mkdir -p -- '$remote_bundle'"
  rsync -a --info=progress2 -e "${RSYNC_SHELL[*]}" "$bundle" "$TARGET:$remote_bundle/"
  rsync -a -e "${RSYNC_SHELL[*]}" "$SCRIPT_DIR/volume-restore.sh" "$SCRIPT_DIR/lib" \
    "$TARGET:$remote_bundle/"

  log "step 4/4: restoring on $TARGET"
  # shellcheck disable=SC2029
  "${SSH[@]}" -t -- "$TARGET" \
    "sudo bash '$remote_bundle/volume-restore.sh' '$remote_bundle/$name' --age-identity '$REMOTE_AGE_IDENTITY' --yes --confirm '$bundle_id'"
else
  log "step 3/4: transferring bundle"
  rsync -a --delete --info=progress2 -e "${RSYNC_SHELL[*]}" \
    "$bundle/" "$TARGET:$remote_bundle/"

  log "verifying bundle on $TARGET"
  # shellcheck disable=SC2029
  "${SSH[@]}" -- "$TARGET" "cd -- '$remote_bundle' && sha256sum -c --quiet --strict SHA256SUMS"

  log "step 4/4: restoring on $TARGET"
  # shellcheck disable=SC2029
  "${SSH[@]}" -t -- "$TARGET" \
    "sudo bash '$remote_bundle/volume-restore.sh' '$remote_bundle' --yes --confirm '$bundle_id'"
fi

log "migration finished"
log "start doco-cd on $TARGET only after checking that no Compose container is running:"
log "  $DOCoCD_START_CMD"
