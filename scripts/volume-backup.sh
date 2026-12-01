#!/usr/bin/env bash
# Manual, quiesced backup of every Docker volume that belongs to a Compose
# project. Dry run by default; nothing is stopped or written without --yes.
#
# See docs/volume-backup-restore.md for the operational runbook.
set -euo pipefail
umask 077

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/volume-backup-common.sh
source "$SCRIPT_DIR/lib/volume-backup-common.sh"

OUT_DIR=$DEFAULT_BACKUP_ROOT
ASSUME_YES=0
INCLUDE_CONTROLLER=0
ENCRYPT_RECIPIENT=""
BUNDLE_PATH_FILE=""

usage() {
  cat <<'EOF'
Usage: volume-backup.sh [options]

Stops every controller and every container of the affected Compose projects,
archives the selected volumes with numeric owners, ACLs and xattrs, writes a
manifest plus checksums, then restarts exactly the containers it stopped.

Without --yes this is a dry run: nothing is stopped or written.

Options:
  --yes                     execute (required)
  --out DIR                 bundle parent directory (default: /var/backups/docker-volumes)
  --only-project NAME       back up only this Compose project (repeatable)
  --exclude-project NAME    skip this Compose project (repeatable)
  --include-controller      also back up doco-cd-main-devnode and doco-cd-updater-devnode
  --encrypt RECIPIENT       age-encrypt the finished bundle and remove the plaintext copy
  --bundle-path-file FILE   write the resulting bundle path to FILE
  -h, --help                show this help

Environment:
  HELPER_IMAGE              helper image (default: debian:12-slim)
  BACKUP_ROOT               default for --out

Exit codes: 0 success, 1 runtime failure, 2 usage error.
EOF
}

while (($#)); do
  case $1 in
    --yes) ASSUME_YES=1 ;;
    --out) OUT_DIR=${2:?missing value for --out}; shift ;;
    --only-project) ONLY_PROJECTS+=("${2:?missing value for --only-project}"); shift ;;
    --exclude-project) EXCLUDE_PROJECTS+=("${2:?missing value for --exclude-project}"); shift ;;
    --include-controller) INCLUDE_CONTROLLER=1 ;;
    --encrypt) ENCRYPT_RECIPIENT=${2:?missing value for --encrypt}; shift ;;
    --bundle-path-file) BUNDLE_PATH_FILE=${2:?missing value for --bundle-path-file}; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown argument: $1" ;;
  esac
  shift
done

require_root
require_docker
for cmd in flock sha256sum du df awk sort install date hostname; do require_cmd "$cmd"; done
[[ -n $ENCRYPT_RECIPIENT ]] && require_cmd age
((INCLUDE_CONTROLLER)) || EXCLUDE_PROJECTS+=("${CONTROLLER_PROJECTS[@]}")

acquire_lock
discover_volumes
select_volumes
((${#VOL_SELECTED[@]} > 0)) || die "no volumes selected"

log "volumes to archive:"
for v in "${VOL_SELECTED[@]}"; do
  log "  $v  project=${VOL_PROJECT[$v]}  driver=${VOL_DRIVER[$v]}  mount=${VOL_MP[$v]}"
done

declare -A PLAN_CONTAINERS=()
while IFS= read -r proj; do
  [[ -n $proj ]] || continue
  while IFS= read -r name; do [[ -n $name ]] && PLAN_CONTAINERS[$name]=1; done < <(project_container_names "$proj")
done < <(selected_projects)
for proj in "${CONTROLLER_STOP_ORDER[@]}"; do
  while IFS= read -r name; do [[ -n $name ]] && PLAN_CONTAINERS[$name]=1; done < <(project_container_names "$proj")
done

if ((${#PLAN_CONTAINERS[@]} > 0)); then
  log "containers that will be stopped:"
  for name in "${!PLAN_CONTAINERS[@]}"; do log "  $name"; done
else
  log "no running containers to stop"
fi

if ((ASSUME_YES == 0)); then
  log "dry run: nothing was stopped or written. Re-run with --yes to execute."
  exit 0
fi

size_bytes=$(estimate_volume_bytes)
parent=$OUT_DIR
if [[ ! -d $parent ]]; then
  parent=$(dirname -- "$OUT_DIR")
  [[ -d $parent ]] || die "backup parent directory does not exist: $parent"
fi
free_kb=$(df -Pk -- "$parent" | awk 'NR==2 {print $4}')
need_kb=$((size_bytes / 1024))
if ((need_kb > 0 && free_kb < need_kb)); then
  die "not enough free space in $OUT_DIR: need ~${need_kb} KiB uncompressed, have ${free_kb} KiB"
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ)
safe_host=$(hostname -s 2>/dev/null || hostname)
safe_host=${safe_host//[^A-Za-z0-9._-]/-}
bundle="$OUT_DIR/volume-backup-${safe_host}-${stamp}"
[[ -e $bundle ]] && bundle="${bundle}-$$"
bundle_id=$(basename -- "$bundle")

mkdir -p -- "$OUT_DIR"
mkdir -p -- "$bundle/volumes" "$bundle/lib"
chmod 700 -- "$OUT_DIR" "$bundle" "$bundle/volumes"
install -m 0700 "$SCRIPT_DIR/volume-restore.sh" "$bundle/volume-restore.sh"
install -m 0600 "$SCRIPT_DIR/lib/volume-backup-common.sh" "$bundle/lib/volume-backup-common.sh"

on_exit() {
  local rc=$?
  if ((rc != 0)); then
    warn "backup failed (exit $rc), restarting containers that were stopped"
    restart_stopped || warn "some containers could not be restarted; check docker ps -a"
  fi
}
trap on_exit EXIT

log "stopping containers"
stop_for_backup
verify_quiesced

declare -a M_NAME=() M_PROJECT=() M_KEY=() M_DRIVER=() M_MP=() M_ARCHIVE=() \
  M_SHA=() M_BYTES=() M_ENTRIES=() M_TREE=() M_CONTAINERS=()

for v in "${VOL_SELECTED[@]}"; do
  log "archiving $v"
  helper_backup_volume "$v" "$bundle/volumes" "$v" || die "tar failed for volume $v"

  archive="volumes/$v.tar.gz"
  [[ -f "$bundle/$archive" ]] || die "archive missing after tar: $archive"
  sha=$(sha256sum -- "$bundle/$archive" | cut -d' ' -f1)
  bytes=$(stat -c %s -- "$bundle/$archive")
  entries=$(<"$bundle/volumes/$v.entries")
  tree=$(<"$bundle/volumes/$v.treehash")
  rm -f -- "$bundle/volumes/$v.entries" "$bundle/volumes/$v.treehash"

  containers=$(volume_all_names "$v" | paste -sd, -)
  M_NAME+=("$v"); M_PROJECT+=("${VOL_PROJECT[$v]}"); M_KEY+=("${VOL_KEY[$v]:-}")
  M_DRIVER+=("${VOL_DRIVER[$v]}"); M_MP+=("${VOL_MP[$v]}")
  M_ARCHIVE+=("$archive"); M_SHA+=("$sha"); M_BYTES+=("$bytes")
  M_ENTRIES+=("$entries"); M_TREE+=("$tree"); M_CONTAINERS+=("$containers")
  log "  ${bytes} bytes, ${entries} entries, sha256 ${sha:0:12}..."
done

created=$(date -u +%Y-%m-%dT%H:%M:%SZ)
docker_version=$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo unknown)

# Human-readable manifest.
{
  printf '{\n'
  printf '  "schema": 1,\n'
  printf '  "bundle_id": "%s",\n' "$(json_escape "$bundle_id")"
  printf '  "created_utc": "%s",\n' "$created"
  printf '  "source_host": "%s",\n' "$(json_escape "$safe_host")"
  printf '  "docker_version": "%s",\n' "$(json_escape "$docker_version")"
  printf '  "helper_image": "%s",\n' "$(json_escape "$HELPER_IMAGE")"
  printf '  "volumes": [\n'
  for i in "${!M_NAME[@]}"; do
    printf '    {\n'
    printf '      "name": "%s",\n' "$(json_escape "${M_NAME[$i]}")"
    printf '      "project": "%s",\n' "$(json_escape "${M_PROJECT[$i]}")"
    printf '      "compose_volume": "%s",\n' "$(json_escape "${M_KEY[$i]}")"
    printf '      "driver": "%s",\n' "$(json_escape "${M_DRIVER[$i]}")"
    printf '      "mountpoint": "%s",\n' "$(json_escape "${M_MP[$i]}")"
    printf '      "archive": "%s",\n' "$(json_escape "${M_ARCHIVE[$i]}")"
    printf '      "sha256": "%s",\n' "${M_SHA[$i]}"
    printf '      "bytes": %s,\n' "${M_BYTES[$i]}"
    printf '      "entries": %s,\n' "${M_ENTRIES[$i]}"
    printf '      "tree_sha256": "%s",\n' "${M_TREE[$i]}"
    printf '      "containers": ['
    IFS=',' read -ra clist <<<"${M_CONTAINERS[$i]}"
    for j in "${!clist[@]}"; do
      [[ -z ${clist[$j]} ]] && continue
      ((j > 0)) && printf ', '
      printf '"%s"' "$(json_escape "${clist[$j]}")"
    done
    printf ']\n'
    printf '    }%s\n' "$([[ $i -lt $((${#M_NAME[@]} - 1)) ]] && echo ',' || true)"
  done
  printf '  ]\n'
  printf '}\n'
} >"$bundle/manifest.json"

# Machine-readable manifest used by volume-restore.sh (no jq dependency).
{
  manifest_header
  for i in "${!M_NAME[@]}"; do
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
      "${M_NAME[$i]}" "${M_PROJECT[$i]}" "${M_KEY[$i]}" "${M_DRIVER[$i]}" \
      "${M_MP[$i]}" "${M_ARCHIVE[$i]}" "${M_SHA[$i]}" "${M_BYTES[$i]}" \
      "${M_ENTRIES[$i]}" "${M_TREE[$i]}"
  done
} >"$bundle/manifest.tsv"

cat >"$bundle/README.txt" <<EOF
Docker volume bundle ${bundle_id}
Created: ${created} on ${safe_host}
Helper image: ${HELPER_IMAGE}
Volumes: ${#M_NAME[@]}

Restore (as root, with no Compose container running):
  sudo bash volume-restore.sh . --yes --confirm ${bundle_id}

The restore script verifies SHA256SUMS first, refuses non-empty volumes unless
--wipe is given, extracts with numeric owner/ACL/xattr preservation, and then
compares the per-volume tree hash. It never starts containers by itself.
See docs/volume-backup-restore.md in the doco-cd-configs repository.
EOF

(
  cd -- "$bundle"
  sha256sum -- volumes/*.tar.gz manifest.json manifest.tsv README.txt \
    volume-restore.sh lib/volume-backup-common.sh >SHA256SUMS
)

restart_stopped
trap - EXIT

final=$bundle
if [[ -n $ENCRYPT_RECIPIENT ]]; then
  log "encrypting bundle for recipient $ENCRYPT_RECIPIENT"
  (cd -- "$OUT_DIR" && tar -czf - "$bundle_id" | age -r "$ENCRYPT_RECIPIENT" -o "${bundle_id}.tar.gz.age")
  rm -rf -- "$bundle"
  final="$OUT_DIR/${bundle_id}.tar.gz.age"
fi

log "bundle written: $final"
log "restore with: sudo bash volume-restore.sh \"$final\" --yes --confirm $bundle_id"
if [[ -n $BUNDLE_PATH_FILE ]]; then
  printf '%s\n' "$final" >"$BUNDLE_PATH_FILE"
fi
