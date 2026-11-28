#!/usr/bin/env bash
# Milvus administration, run by an operator on the Docker host. It uses the
# Milvus root account: never run it from, or copy it to, an agent host.
set -euo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage: admin.sh init                create the LiteLLM roles and users (safe to repeat)
       admin.sh grant COLLECTION    grant a collection to the codesearch users (safe to repeat)
       admin.sh revoke COLLECTION   revoke those grants again (safe to repeat)
       admin.sh purge COLLECTION    hard-delete soft-deleted entities, flush, compact
USAGE
  exit 2
}

RW=litellm_codesearch_rw
RO=litellm_codesearch_ro

container_env() { docker exec "$1" printenv "$2"; }

# Credentials travel over stdin so that they never appear in process arguments.
api() {
  local path=$1 body response
  body=$(printf '%s' "$2" | sed 's/\\/\\\\/g; s/"/\\"/g')
  response=$(printf 'header = "Authorization: Bearer root:%s"\nheader = "Content-Type: application/json"\ndata = "%s"\n' "$ROOT" "$body" |
    docker exec -i milvus curl --silent --show-error --fail --config - "http://localhost:19530/v2/vectordb/$path")
  if ! grep -Eq '"code": ?0([,}])' <<<"$response"; then
    echo "Milvus rejected $path: $response" >&2
    return 1
  fi
  printf '%s\n' "$response"
}

ensure_user() { # user password
  local roles users
  roles=$(api roles/list '{}')
  grep -q "\"$1\"" <<<"$roles" || api roles/create "{\"roleName\":\"$1\"}" >/dev/null
  users=$(api users/list '{}')
  if ! grep -q "\"$1\"" <<<"$users"; then
    api users/create "{\"userName\":\"$1\",\"password\":\"$2\"}" >/dev/null
  fi
  api users/grant_role "{\"userName\":\"$1\",\"roleName\":\"$1\"}" >/dev/null
  echo "Ready: $1"
}

# The password LiteLLM actually uses, taken from its "user:password" token.
password_from_litellm() {
  local token
  token=$(container_env litellm "$1")
  printf '%s' "${token#*:}"
}

privileges() { # grant|revoke role collection privilege...
  local action=$1 role=$2 collection=$3 privilege
  shift 3
  for privilege in "$@"; do
    api "roles/${action}_privilege_v2" "{\"roleName\":\"$role\",\"dbName\":\"default\",\"collectionName\":\"$collection\",\"privilege\":\"$privilege\"}" >/dev/null
  done
  echo "${action^} on $collection for $role: $*"
}

command=${1:-}
case "$command" in
  init) [[ $# -eq 1 ]] || usage ;;
  grant | revoke | purge)
    [[ $# -eq 2 ]] || usage
    [[ $2 =~ ^[A-Za-z_][A-Za-z0-9_]{0,254}$ ]] || { echo "Invalid collection name" >&2; exit 2; }
    ;;
  *) usage ;;
esac

ROOT=${MILVUS_ROOT_PASSWORD:-$(container_env milvus COMMON_SECURITY_DEFAULTROOTPASSWORD)}

case "$command" in
  init)
    rw_password=$(password_from_litellm MILVUS_CODESEARCH_RW_TOKEN)
    ro_password=$(password_from_litellm MILVUS_CODESEARCH_RO_TOKEN)
    ensure_user "$RW" "$rw_password"
    ensure_user "$RO" "$ro_password"
    ;;
  grant | revoke)
    # Deliberately no Delete, Drop or schema privileges.
    privileges "$command" "$RW" "$2" Search Query Insert Upsert
    privileges "$command" "$RO" "$2" Search Query
    ;;
  purge)
    api entities/delete "{\"collectionName\":\"$2\",\"filter\":\"deleted == true\"}"
    api collections/flush "{\"collectionName\":\"$2\"}"
    api collections/compact "{\"collectionName\":\"$2\"}"
    ;;
esac
