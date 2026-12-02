#!/usr/bin/env bash
# Shared helpers for scripts/volume-backup.sh, volume-restore.sh and volume-migrate.sh.
# Sourced, not executed. Requires bash 4.4+ and a reachable Docker daemon.

set -euo pipefail

# Pin the helper image so archives are produced by a known tar version.
HELPER_IMAGE="${HELPER_IMAGE:-debian:12-slim}"
DEFAULT_BACKUP_ROOT="${DEFAULT_BACKUP_ROOT:-/var/backups/docker-volumes}"

# The updater reconciles the main controller, so it must stop first and start last.
CONTROLLER_PROJECTS=(doco-cd-main-devnode doco-cd-updater-devnode)
CONTROLLER_STOP_ORDER=(doco-cd-updater-devnode doco-cd-main-devnode)

LOCK_FILE="${LOCK_FILE:-/run/lock/doco-cd-volume-backup.lock}"

# Exact bootstrap command from README.md. Restore never runs it implicitly.
DOCoCD_START_CMD='docker compose --project-name doco-cd-main-devnode --env-file /etc/doco-cd/bootstrap.env -f apps/doco-cd/compose.main-devnode.yaml up -d'

log()  { printf '%s %s\n'       "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
warn() { printf '%s WARN  %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die()  { printf '%s ERROR %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; exit 1; }

require_root() { [[ ${EUID:-$(id -u)} -eq 0 ]] || die "run as root (sudo)"; }
require_cmd()  { command -v "$1" >/dev/null 2>&1 || die "missing command: $1"; }

require_docker() {
  require_cmd docker
  docker info >/dev/null 2>&1 || die "docker daemon not reachable"
}

acquire_lock() {
  local dir
  require_cmd flock
  dir=$(dirname -- "$LOCK_FILE")
  [[ -d $dir ]] || mkdir -p -- "$dir"
  exec 9>"$LOCK_FILE" || die "cannot open lock file $LOCK_FILE"
  flock -n 9 || die "another backup or restore is running ($LOCK_FILE)"
}

json_escape() {
  local s=${1-}
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}
  s=${s//$'\t'/\\t}
  s=${s//$'\r'/}
  printf '%s' "$s"
}

# ---------------------------------------------------------------------------
# Volume discovery
# ---------------------------------------------------------------------------

declare -A VOL_PROJECT=() VOL_KEY=() VOL_DRIVER=() VOL_MP=()
declare -a VOL_ORDER=()
declare -a VOL_SELECTED=()

_volume_add() {
  local name=$1 hinted_project=${2:-} info driver project key mp
  [[ -n $name ]] || return 0

  if [[ -n ${VOL_PROJECT[$name]+x} ]]; then
    if [[ -n $hinted_project && -z ${VOL_PROJECT[$name]} ]]; then
      VOL_PROJECT[$name]=$hinted_project
    fi
    return 0
  fi

  if [[ ! $name =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]]; then
    warn "skipping volume with unsupported name: $name"
    return 0
  fi

  info=$(docker volume inspect --format \
    '{{.Driver}}|{{with .Labels}}{{index . "com.docker.compose.project"}}{{end}}|{{with .Labels}}{{index . "com.docker.compose.volume"}}{{end}}|{{.Mountpoint}}' \
    "$name" 2>/dev/null) || { warn "cannot inspect volume: $name"; return 0; }
  IFS='|' read -r driver project key mp <<<"$info"

  [[ -n $project ]] || project=$hinted_project
  if [[ -z $project ]]; then
    warn "skipping volume without Compose project label: $name"
    return 0
  fi

  VOL_ORDER+=("$name")
  VOL_PROJECT[$name]=$project
  VOL_KEY[$name]=$key
  VOL_DRIVER[$name]=$driver
  VOL_MP[$name]=$mp
}

discover_volumes() {
  VOL_PROJECT=(); VOL_KEY=(); VOL_DRIVER=(); VOL_MP=(); VOL_ORDER=()
  local v c proj
  while IFS= read -r v; do
    [[ -n $v ]] && _volume_add "$v" ""
  done < <(docker volume ls -q --filter label=com.docker.compose.project)

  # Union with container mounts so anonymous volumes of Compose services are seen too.
  while IFS= read -r c; do
    [[ -n $c ]] || continue
    proj=$(docker inspect --format \
      '{{with .Config.Labels}}{{index . "com.docker.compose.project"}}{{end}}' \
      "$c" 2>/dev/null || true)
    while IFS= read -r v; do
      [[ -n $v ]] && _volume_add "$v" "$proj"
    done < <(docker inspect --format \
      '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}' \
      "$c" 2>/dev/null || true)
  done < <(docker ps -aq --filter label=com.docker.compose.project)
}

ONLY_PROJECTS=()
EXCLUDE_PROJECTS=()

select_volumes() {
  VOL_SELECTED=()
  local name project x keep
  for name in "${VOL_ORDER[@]}"; do
    project=${VOL_PROJECT[$name]}
    keep=1
    if ((${#ONLY_PROJECTS[@]} > 0)); then
      keep=0
      for x in "${ONLY_PROJECTS[@]}"; do
        if [[ $project == "$x" ]]; then keep=1; break; fi
      done
    fi
    for x in "${EXCLUDE_PROJECTS[@]}"; do
      if [[ $project == "$x" ]]; then keep=0; break; fi
    done
    if ((keep)); then VOL_SELECTED+=("$name"); fi
  done
}

selected_projects() {
  local v
  if ((${#VOL_SELECTED[@]} == 0)); then return 0; fi
  for v in "${VOL_SELECTED[@]}"; do printf '%s\n' "${VOL_PROJECT[$v]}"; done | sort -u
}

# ---------------------------------------------------------------------------
# Container state
# ---------------------------------------------------------------------------

declare -a STOPPED=()

project_container_ids()  { docker ps -q --filter "label=com.docker.compose.project=$1"; }
project_container_names(){ docker ps --filter "label=com.docker.compose.project=$1" --format '{{.Names}}'; }
volume_container_ids()   { docker ps -q --filter "volume=$1"; }
volume_all_names()       { docker ps -aq --filter "volume=$1" --format '{{.Names}}'; }

_stop_id() {
  local id=$1
  if [[ " ${STOPPED[*]-} " == *" $id "* ]]; then return 0; fi
  log "stopping container $id"
  docker stop -t 60 "$id" >/dev/null
  STOPPED+=("$id")
}

# Stops controllers first (updater, then main), then every container of the
# selected projects, then anything else still mounting a selected volume.
stop_for_backup() {
  local proj id v
  for proj in "${CONTROLLER_STOP_ORDER[@]}"; do
    while IFS= read -r id; do
      [[ -n $id ]] && _stop_id "$id"
    done < <(project_container_ids "$proj")
  done

  while IFS= read -r proj; do
    [[ -n $proj ]] || continue
    while IFS= read -r id; do
      [[ -n $id ]] && _stop_id "$id"
    done < <(project_container_ids "$proj")
  done < <(selected_projects)

  for v in "${VOL_SELECTED[@]}"; do
    while IFS= read -r id; do
      [[ -n $id ]] && _stop_id "$id"
    done < <(volume_container_ids "$v")
  done
}

verify_quiesced() {
  local v proj id bad=0
  for v in "${VOL_SELECTED[@]}"; do
    while IFS= read -r id; do
      [[ -n $id ]] || continue
      warn "container still running with volume $v: $id"
      bad=1
    done < <(volume_container_ids "$v")
  done
  for proj in "${CONTROLLER_PROJECTS[@]}"; do
    while IFS= read -r id; do
      [[ -n $id ]] || continue
      warn "controller container still running ($proj): $id"
      bad=1
    done < <(project_container_ids "$proj")
  done
  ((bad == 0)) || die "containers are still running; aborting"
}

# Restarts exactly the containers stopped above, in reverse order: applications
# first, then doco-cd, then the updater.
restart_stopped() {
  local i id
  for ((i = ${#STOPPED[@]} - 1; i >= 0; i--)); do
    id=${STOPPED[$i]}
    if ! docker inspect --format '{{.State.Running}}' "$id" >/dev/null 2>&1; then
      warn "container no longer exists, cannot restart: $id"
      continue
    fi
    docker start "$id" >/dev/null || warn "failed to restart container $id"
  done
  STOPPED=()
}

# ---------------------------------------------------------------------------
# Helper container operations
# ---------------------------------------------------------------------------

helper_backup_volume() { # $1=volume $2=archive dir $3=safe name
  local vol=$1 dir=$2 name=$3
  docker run --rm --network none -e VOL_NAME="$name" \
    -v "$vol":/source:ro -v "$dir":/backup \
    "$HELPER_IMAGE" sh -euc '
      cd /source
      find . -printf "%P\t%y\t%U\t%G\t%m\t%Ts\t%n\n" | LC_ALL=C sort > "/backup/$VOL_NAME.tree"
      sha256sum "/backup/$VOL_NAME.tree" | cut -d" " -f1 > "/backup/$VOL_NAME.treehash"
      tar --numeric-owner --acls --xattrs --xattrs-include="*" --selinux \
          -czf "/backup/$VOL_NAME.tar.gz" .
      tar -tzf "/backup/$VOL_NAME.tar.gz" | wc -l > "/backup/$VOL_NAME.entries"
    '
}

helper_restore_volume() { # $1=volume $2=archive dir $3=safe name; prints tree hash
  local vol=$1 dir=$2 name=$3
  docker run --rm --network none -e VOL_NAME="$name" \
    -v "$vol":/target -v "$dir":/backup:ro \
    "$HELPER_IMAGE" sh -euc '
      tar --numeric-owner --same-owner --same-permissions --acls \
          --xattrs --xattrs-include="*" --selinux \
          -xpf "/backup/$VOL_NAME.tar.gz" -C /target
      cd /target
      find . -printf "%P\t%y\t%U\t%G\t%m\t%Ts\t%n\n" | LC_ALL=C sort | sha256sum
    '
}

helper_wipe_volume() {
  docker run --rm --network none -v "$1":/target "$HELPER_IMAGE" \
    sh -euc 'find /target -mindepth 1 -delete'
}

volume_is_empty() {
  local out
  out=$(docker run --rm --network none -v "$1":/target "$HELPER_IMAGE" \
    sh -euc 'find /target -mindepth 1 -print -quit')
  [[ -z $out ]]
}

volume_exists() { docker volume inspect "$1" >/dev/null 2>&1; }

volume_field() { # $1=volume $2=Driver|Mountpoint
  docker volume inspect --format "{{.$2}}" "$1"
}

create_compose_volume() { # $1=name $2=project $3=compose volume key $4=driver
  local args=(volume create --driver "$4")
  [[ -n $2 ]] && args+=(--label "com.docker.compose.project=$2")
  [[ -n $3 ]] && args+=(--label "com.docker.compose.volume=$3")
  args+=("$1")
  docker "${args[@]}" >/dev/null
}

estimate_volume_bytes() {
  local v total=0 b
  for v in "${VOL_SELECTED[@]}"; do
    b=$(du -sb -- "${VOL_MP[$v]}" 2>/dev/null | cut -f1 || true)
    [[ -n $b ]] && total=$((total + b))
  done
  printf '%s' "$total"
}

# Prints "name<TAB>project<TAB>key<TAB>driver<TAB>mountpoint<TAB>archive<TAB>sha256<TAB>bytes<TAB>entries<TAB>tree_sha256"
manifest_header() {
  printf '#name\tproject\tcompose_volume\tdriver\tmountpoint\tarchive\tsha256\tbytes\tentries\ttree_sha256\n'
}
