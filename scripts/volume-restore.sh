#!/usr/bin/env bash
# Restore a volume bundle produced by volume-backup.sh.
#
# Safety: requires --yes AND --confirm <bundle-id>, refuses to run while any
# Compose container is running, refuses non-empty target volumes unless --wipe
# is given, and never starts doco-cd implicitly.
set -euo pipefail
umask 077

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/volume-backup-common.sh
source "$SCRIPT_DIR/lib/volume-backup-common.sh"

BUNDLE=""
ASSUME_YES=0
CONFIRM=""
WIPE=0
START_DOCOCD=0
AGE_IDENTITY=""
CLEANUP_DIR=""

usage() {
  cat <<'EOF'
Usage: volume-restore.sh BUNDLE [options]

Restores every volume listed in the bundle manifest, recreating missing volumes
with Compose labels so doco-cd adopts them on its next deployment.

Without --yes this is a dry run that only verifies the bundle.

Options:
  --yes                     execute (required)
  --confirm BUNDLE_ID       type the bundle id from the manifest (required)
  --wipe                    delete existing volume content before restoring
  --age-identity FILE       age identity for an encrypted *.tar.gz.age bundle
  --start-doco-cd           run the doco-cd bootstrap command after a successful restore
  --bundle PATH             bundle path (alternative to the positional argument)
  -h, --help                show this help

Environment:
  HELPER_IMAGE              helper image (default: debian:12-slim)

Exit codes: 0 success, 1 runtime failure, 2 usage error.
EOF
}

while (($#)); do
  case $1 in
    --yes) ASSUME_YES=1 ;;
    --confirm) CONFIRM=${2:?missing value for --confirm}; shift ;;
    --wipe) WIPE=1 ;;
    --age-identity) AGE_IDENTITY=${2:?missing value for --age-identity}; shift ;;
    --start-doco-cd) START_DOCOCD=1 ;;
    --bundle) BUNDLE=${2:?missing value for --bundle}; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) usage >&2; die "unknown argument: $1" ;;
    *)
      [[ -z $BUNDLE ]] || die "unexpected argument: $1"
      BUNDLE=$1
      ;;
  esac
  shift
done

[[ -n $BUNDLE ]] || { usage >&2; die "bundle path required"; }

require_root
require_docker
for cmd in sha256sum awk sort tar find sed; do require_cmd "$cmd"; done

cleanup() { [[ -n $CLEANUP_DIR ]] && rm -rf -- "$CLEANUP_DIR" || true; }
trap cleanup EXIT

if [[ -f $BUNDLE && $BUNDLE == *.age ]]; then
  require_cmd age
  [[ -n $AGE_IDENTITY ]] || die "--age-identity is required for an encrypted bundle"
  CLEANUP_DIR=$(mktemp -d)
  age -d -i "$AGE_IDENTITY" -- "$BUNDLE" | tar -xzf - -C "$CLEANUP_DIR"
  inner=$(find "$CLEANUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'volume-backup-*' -print -quit)
  [[ -n $inner ]] || die "encrypted archive does not contain a volume-backup-* directory"
  BUNDLE=$inner
fi

[[ -d $BUNDLE ]] || die "bundle directory not found: $BUNDLE"
BUNDLE=$(cd -- "$BUNDLE" && pwd)
BUNDLE_ID=$(basename -- "$BUNDLE")
[[ -f $BUNDLE/manifest.tsv ]] || die "manifest.tsv missing in $BUNDLE"
[[ -f $BUNDLE/SHA256SUMS ]] || die "SHA256SUMS missing in $BUNDLE"

log "verifying bundle checksums"
(cd -- "$BUNDLE" && sha256sum -c --quiet --strict SHA256SUMS)

declare -a V_NAME=() V_PROJECT=() V_KEY=() V_DRIVER=() V_ARCHIVE=() V_SHA=() V_TREE=()
while IFS=$'\t' read -r name project key driver mp archive sha bytes entries tree; do
  [[ -z $name || $name == '#'* ]] && continue
  [[ $name =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "invalid volume name in manifest: $name"
  [[ $archive == "volumes/$name.tar.gz" ]] || die "unexpected archive path for $name: $archive"
  [[ -f $BUNDLE/$archive ]] || die "archive missing: $archive"
  actual=$(sha256sum -- "$BUNDLE/$archive" | cut -d' ' -f1)
  [[ $actual == "$sha" ]] || die "checksum mismatch for $archive"
  V_NAME+=("$name"); V_PROJECT+=("$project"); V_KEY+=("$key")
  V_DRIVER+=("$driver"); V_ARCHIVE+=("$archive"); V_SHA+=("$sha"); V_TREE+=("$tree")
done <"$BUNDLE/manifest.tsv"

((${#V_NAME[@]} > 0)) || die "manifest lists no volumes"

log "bundle $BUNDLE_ID (${#V_NAME[@]} volumes, created from $(sed -n 's/.*"source_host": "\(.*\)",/\1/p' "$BUNDLE/manifest.json" | head -n1))"
for i in "${!V_NAME[@]}"; do
  log "  ${V_NAME[$i]}  project=${V_PROJECT[$i]}  driver=${V_DRIVER[$i]}"
done

if ((ASSUME_YES == 0)); then
  log "dry run: bundle verified, nothing was written."
  log "re-run with: sudo $0 \"$BUNDLE\" --yes --confirm $BUNDLE_ID"
  exit 0
fi

[[ -n $CONFIRM ]] || die "--confirm <bundle-id> required (bundle id: $BUNDLE_ID)"
[[ $CONFIRM == "$BUNDLE_ID" ]] || die "confirmation mismatch: expected $BUNDLE_ID"

running=$(docker ps -q --filter label=com.docker.compose.project)
if [[ -n $running ]]; then
  docker ps --filter label=com.docker.compose.project --format '  {{.Names}} ({{.Label "com.docker.compose.project"}})' >&2 || true
  die "Compose containers are running; stop the updater first, then doco-cd, then the apps"
fi

# First pass: validate every target before touching anything.
declare -a V_ACTION=() V_EMPTY=()
declare -a NONEMPTY=()
for i in "${!V_NAME[@]}"; do
  name=${V_NAME[$i]}
  if volume_exists "$name"; then
    existing_driver=$(volume_field "$name" Driver)
    [[ $existing_driver == "${V_DRIVER[$i]}" ]] \
      || die "volume $name uses driver $existing_driver, bundle expects ${V_DRIVER[$i]}"
    if volume_is_empty "$name"; then
      V_EMPTY[i]=1
    else
      V_EMPTY[i]=0
      ((WIPE)) || NONEMPTY+=("$name")
    fi
    V_ACTION[i]=reuse
  else
    V_EMPTY[i]=1
    V_ACTION[i]=create
  fi
done

if ((${#NONEMPTY[@]} > 0)); then
  warn "existing volumes are not empty: ${NONEMPTY[*]}"
  die "re-run with --wipe to delete their content, or remove those volumes manually"
fi

# Second pass: create, wipe, extract, verify.
for i in "${!V_NAME[@]}"; do
  name=${V_NAME[$i]}
  if [[ ${V_ACTION[$i]} == create ]]; then
    log "creating volume $name (project=${V_PROJECT[$i]}, key=${V_KEY[$i]})"
    create_compose_volume "$name" "${V_PROJECT[$i]}" "${V_KEY[$i]}" "${V_DRIVER[$i]}"
  fi

  busy=$(volume_container_ids "$name")
  [[ -z $busy ]] || die "a container is still using volume $name; stop it first"

  if ((WIPE)) && [[ ${V_EMPTY[$i]} == 0 ]]; then
    log "wiping $name"
    helper_wipe_volume "$name"
  fi

  log "restoring $name"
  actual=$(helper_restore_volume "$name" "$BUNDLE/volumes" "$name" | awk '{print $1}')
  if [[ $actual != "${V_TREE[$i]}" ]]; then
    die "post-restore metadata mismatch for $name (expected ${V_TREE[$i]}, got $actual)"
  fi
  log "  metadata and ownership verified"
done

log "restore complete: ${#V_NAME[@]} volumes from $BUNDLE_ID"
log "doco-cd was not started. If this is the first start on a new host, run from the repository root:"
log "  $DOCoCD_START_CMD"
log "The first poll deploys every stack onto the restored data."

if ((START_DOCOCD)); then
  [[ -f apps/doco-cd/compose.main-devnode.yaml ]] \
    || die "--start-doco-cd requires the repository root as working directory"
  log "starting doco-cd"
  bash -c "$DOCoCD_START_CMD"
fi
