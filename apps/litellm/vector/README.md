# Milvus vector backend

Self-hosted Milvus 2.6 standalone (with etcd and MinIO), deployed by Doco-CD as the
`milvus` stack from the official, unmodified images. Clients reach it only through
the LiteLLM pass-through `https://api.s3tupw1zard.dev/milvus/...` with a restricted
virtual key. There are no host ports.

Nothing here has been run against a live Milvus yet. Pass the "Go-live gate"
before registering any alias or issuing any virtual key.

## Before merging

Merging deploys automatically. The `litellm` stack now needs the network and the
secrets below, so its redeployment fails if either is missing.

1. Create the internal network once on the Docker host:

       docker network create --internal milvus-api

2. Create the Infisical folder `/milvus` (prod), give the Doco-CD identity read
   access, and create the secrets. The bootstrap only creates missing values:

       bash scripts/generate-secrets.sh --infisical milvus
       bash scripts/generate-secrets.sh --infisical milvus --apply

   `bash scripts/generate-secrets.sh milvus` prints fresh `NAME=value` lines for
   manual entry. Never use it to replace existing values.

3. Check host capacity: limits are 8 GB / 4 CPUs (Milvus), 2 GB (MinIO) and
   1 GB (etcd).

| Secret in `/milvus` | Used by |
| --- | --- |
| `MILVUS_ROOT_PASSWORD` | Milvus only; administrators |
| `MILVUS_MINIO_ACCESS_KEY`, `MILVUS_MINIO_SECRET_KEY` | MinIO and Milvus |
| `MILVUS_CODESEARCH_RW_PASSWORD` | LiteLLM |
| `MILVUS_CODESEARCH_RO_PASSWORD` | LiteLLM |

**Changing a password in Infisical alone rotates nothing in Milvus**, and
`admin.sh init` does not help: see "Rotating a password".

## Network topology

Two separate internal networks:

| Network | Members | Purpose |
| --- | --- | --- |
| `milvus-api` (external, created with `--internal`) | `litellm`, `milvus` | Milvus API |
| `milvus_backend` (owned by this stack, `internal: true`) | `milvus`, `etcd`, `minio` | Metadata and object storage |

LiteLLM is not on the backend network and cannot reach etcd or MinIO. Nothing else
may join either network; adding a member requires reviewing this section.

**Why etcd without authentication is acceptable:** only Milvus and MinIO share a
network with it, it publishes no port and has no route to or from other stacks.
This does not protect against the Docker host, anyone with access to the Docker
daemon, or a compromised Milvus or MinIO container; all of these are trusted here
(Milvus owns the etcd data anyway). If any other service ever needs this network,
enable etcd authentication first. MinIO has credentials in addition.

Compose cannot enforce the `--internal` flag of the external network. Check it:

    docker network inspect milvus-api --format '{{.Internal}}'

## Go-live gate (mandatory, in this order)

Index permissions are not a security boundary for Milvus; enforce least privilege
with dedicated Milvus RBAC users. In particular, **the `_ro` alias is not a write
protection** until step 3 has proven that Milvus itself rejects writes by the
read-only user. Do not start a step before the previous one has succeeded.

### 1. Deploy without virtual keys

Deploy the stack. Issue no virtual key with Milvus index permissions and register
no index alias (`/v1/indexes`) for these stores. All containers must be healthy.

### 2. Create the users

On the Docker host:

    bash apps/litellm/vector/admin.sh init
    bash apps/litellm/vector/admin.sh init   # second run must also exit 0

Roles and users are created only if missing, and the script never changes the
password of an existing user or removes a role or privilege. It sends
`users/grant_role` unconditionally on every run. Whether Milvus 2.6.27 accepts
re-granting an existing role as success is **unverified**, so this step runs
`init` twice and requires the second run to exit 0 as well; `admin.sh` aborts on
any non-zero Milvus code.

### 3. Prove RBAC directly against Milvus

These requests run inside the `milvus` container, so LiteLLM is not in the path.
Enter the passwords from Infisical `/milvus` (`MILVUS_CODESEARCH_RO_PASSWORD`,
`MILVUS_ROOT_PASSWORD`). Run in bash on the Docker host:

    read -rsp 'RO password: ' RO_PASSWORD; echo
    read -rsp 'Root password: ' ROOT_PASSWORD; echo
    milvus() { # ro|root path json
      local login="litellm_codesearch_ro:$RO_PASSWORD"
      [[ $1 == root ]] && login="root:$ROOT_PASSWORD"
      printf 'header = "Authorization: Bearer %s"\n' "$login" |
        docker exec -i milvus curl -sS --config - -H 'Content-Type: application/json' \
          -w '\nHTTP %{http_code}\n' -d "$3" "http://localhost:19530/v2/vectordb/$2"
    }

**Setup.** A throwaway collection with one row; never use a collection with real
data, because a failing check really deletes or drops. If `rbac_check` already
exists, stop and find out why. Both requests must return `"code":0`.

    milvus root collections/create '{"collectionName":"rbac_check","schema":{"autoId":false,"enableDynamicField":false,"fields":[{"fieldName":"id","dataType":"Int64","isPrimary":true},{"fieldName":"vector","dataType":"FloatVector","elementTypeParams":{"dim":"4"}},{"fieldName":"deleted","dataType":"Bool"}]},"indexParams":[{"fieldName":"vector","indexName":"vector","metricType":"L2"}]}'
    milvus root entities/insert '{"collectionName":"rbac_check","data":[{"id":1,"vector":[0.1,0.2,0.3,0.4],"deleted":false}]}'
    bash apps/litellm/vector/admin.sh grant rbac_check

**Exact rights.** The first request must list only the role
`litellm_codesearch_ro`. The second must list only `Search` and `Query`, on
collections in `default` that you granted.

    milvus root users/describe '{"userName":"litellm_codesearch_ro"}'
    milvus root roles/describe '{"roleName":"litellm_codesearch_ro","dbName":"default"}'

`"dbName":"*"` is not proven to act as a wildcard in v2.6.27 and the grants are
on `default`, so the gate queries `default` explicitly. The built-in `public`
role is not a pass/fail criterion here: its exact rights are **unverified** (see
"Access model").

**Reads must work:** `HTTP 200`, `"code":0` and the row with `id` 1 in `data`.

    milvus ro entities/search '{"collectionName":"rbac_check","data":[[0.1,0.2,0.3,0.4]],"annsField":"vector","limit":1,"outputFields":["id"],"consistencyLevel":"Strong"}'
    milvus ro entities/query  '{"collectionName":"rbac_check","filter":"id == 1","outputFields":["id"],"consistencyLevel":"Strong"}'
    milvus ro entities/get    '{"collectionName":"rbac_check","id":[1],"outputFields":["id"],"consistencyLevel":"Strong"}'

**Writes must be denied.** Run them in this order:

    milvus ro entities/insert '{"collectionName":"rbac_check","data":[{"id":2,"vector":[0.1,0.2,0.3,0.4],"deleted":false}]}'
    milvus ro entities/upsert '{"collectionName":"rbac_check","data":[{"id":1,"vector":[0.4,0.3,0.2,0.1],"deleted":true}]}'
    milvus ro entities/delete '{"collectionName":"rbac_check","filter":"id == 1"}'
    milvus ro collections/drop '{"collectionName":"rbac_check"}'

Each must answer `HTTP 403` with a body of this form:

    {"code":65535,"message":"rpc error: code = PermissionDenied desc = PrivilegeInsert: permission deny to litellm_codesearch_ro in the `default` database"}

The privilege named is, in order, `PrivilegeInsert`, `PrivilegeUpsert`,
`PrivilegeDelete` and `PrivilegeDropCollection` (for drop, the database in the
message may differ). This form was derived from the v2.6.27 source and has not
been observed on a running instance.

**Anything else fails the gate**, including `HTTP 200` with a non-zero `code`
(the request was rejected for another reason, so RBAC was not tested), `HTTP 401`
(wrong password) and a different error text. Do not continue; investigate.

**Confirm and clean up.** The query must still return exactly row 1 with
`"deleted":false`. Then revoke the grants before dropping the collection.

    milvus root entities/query '{"collectionName":"rbac_check","filter":"id >= 0","outputFields":["id","deleted"],"consistencyLevel":"Strong"}'
    bash apps/litellm/vector/admin.sh revoke rbac_check
    milvus root collections/drop '{"collectionName":"rbac_check"}'
    unset RO_PASSWORD ROOT_PASSWORD; unset -f milvus

Also confirm that delete and drop are denied for `litellm_codesearch_rw` and that
neither user can read an ungranted collection.

### 4. Only now: aliases and virtual keys

Register collections and aliases and issue keys as described under "Registering a
collection". Repeat step 3 after every Milvus image update, metadata restore or
manual RBAC change.

## Access model

| LiteLLM store | Milvus user | Privileges per granted collection |
| --- | --- | --- |
| `milvus-codesearch-rw` | `litellm_codesearch_rw` | Search, Query, Insert, Upsert |
| `milvus-codesearch-ro` | `litellm_codesearch_ro` | Search, Query |

Neither user is granted deleting entities or creating, changing or dropping
collections. The read-only user is granted no data or schema write, but Milvus
gives every user more than the table shows:

- Through the built-in `public` role: read-only metadata access. The exact set
  (`DescribeCollection`, `ListAliases`, `IndexDetail`) is **unverified** for
  v2.6.27 and is not a pass/fail criterion of the gate.
- Inherently: managing its own user (including changing its own password), reading
  its own grants, and calls that require no privilege, such as listing databases
  or checking whether a collection exists.

Apart from the unverified `public`-role set, this is based on the v2.6.27 source
for the REST API; gRPC calls were not audited.

`admin.sh grant` and `revoke` send the same request on every run, but whether
Milvus 2.6.27 accepts re-granting or re-revoking an existing privilege as success
is **unverified**. Check the exit status; `grant` only adds and never removes
privileges that someone granted by hand.

All collections granted to one user form **one trust domain**: assume that any
key with access to one of them can reach all of them at that user's level. A
project or tenant that must be isolated needs its own Milvus users, passwords and LiteLLM
stores, not just another index.

Never give agents the LiteLLM master key, a proxy-admin key or the Milvus root
password. Proxy-admin keys skip the index permission checks.

**Load-bearing invariant: these store IDs must stay invalid as Milvus collection
names.** The `vector_store_registry` entries in `config.yaml` carry no `team_id`,
so LiteLLM's `can_user_access_vector_store` lets *every* authenticated key call
`/v1/vector_stores/{vector_store_id}` with that store's Milvus credentials;
`allowed_vector_store_indexes` and the `/milvus` pass-through do not apply to
that route. The only thing preventing data access through it is that
`milvus-codesearch-rw` and `milvus-codesearch-ro` contain hyphens, which Milvus
forbids in collection names, so the lookup cannot resolve to a collection. Never
rename these `vector_store_id` values to a valid Milvus collection name, and
never create a collection with one of these names.

## Registering a collection

All steps are administrative. Steps 3 and 4 require a passed go-live gate.

1. Create the collection as `root`, with the schema, index and load state the
   client needs, in the **`default` database** and with a globally unique name. The
   schema must contain a `Bool` field named `deleted`.
2. Grant it to the Milvus users:

       bash apps/litellm/vector/admin.sh grant codesearch_chunks_v1

3. Register two LiteLLM index aliases with the master key, one per access level:

       curl -sS https://api.s3tupw1zard.dev/v1/indexes \
         -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' \
         -d '{"index_name":"codesearch_chunks","litellm_params":{"vector_store_index":"codesearch_chunks_v1","vector_store_name":"milvus-codesearch-rw"}}'

       curl -sS https://api.s3tupw1zard.dev/v1/indexes \
         -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' \
         -d '{"index_name":"codesearch_chunks_ro","litellm_params":{"vector_store_index":"codesearch_chunks_v1","vector_store_name":"milvus-codesearch-ro"}}'

   Indexes live in the LiteLLM database, not in `config.yaml`. The running proxy
   picks them up on its periodic database reload.

   Verify both entries immediately. `/v1/indexes` does not validate
   `vector_store_name` against `config.yaml`, so a typo or a wrong store only
   surfaces as a 500 on the first client request:

       curl -sS https://api.s3tupw1zard.dev/v1/indexes \
         -H "Authorization: Bearer $LITELLM_MASTER_KEY"

   The response must contain both `index_name` values with the expected
   `vector_store_index` and `vector_store_name`.

   **A wrong alias cannot be fixed through the API.** In LiteLLM 1.111.0
   `/v1/indexes` has only `POST` (create) and `GET` (list) — no update and no
   delete — and `POST` rejects an existing `index_name` with 400. The periodic
   reload only upserts rows; it never removes an entry. Correct or delete the
   row in the LiteLLM Postgres database and restart the proxy. A database change
   alone does not remove an entry from the running process, so restart as well.

4. Grant a virtual key access (`/key/generate` or `/key/update`, proxy admin only).
   Writer:

       "allowed_vector_store_indexes": [{"index_name": "codesearch_chunks", "index_permissions": ["read", "write"]}]

   Reader, which must use the `_ro` alias:

       "allowed_vector_store_indexes": [{"index_name": "codesearch_chunks_ro", "index_permissions": ["read"]}]

   Never grant a reader the read-write alias.

## Client usage

Send the **alias** as `collectionName`; LiteLLM replaces it with the real name.
Authenticate with the virtual key. Supported endpoints:

| Permission | `POST /milvus/v2/vectordb/entities/...` |
| --- | --- |
| `read` | `search`, `query`, `get` |
| `write` | `upsert`, `insert` |

**Never send `dbName`.** LiteLLM forwards it unchanged, while its alias lookup only
considers the collection name. Everything lives in `default` with unique names.
`partitionName(s)` is forwarded too and is not an access boundary.

Milvus reports many errors as HTTP 200 with a non-zero `code`; check the body.

## Soft-delete contract

No hard deletes go through LiteLLM.

- Every inserted or upserted entity sets `deleted`; live entities use `false`.
- To delete, upsert the entity with the same primary key and `deleted: true`
  (send all required fields unless using Milvus partial update).
- Every search and query sends `"filter": "deleted == false"`, combined with any
  other condition as `deleted == false and (...)`. `get` cannot filter, so check
  `deleted` in the result.

This is a client contract: neither LiteLLM nor Milvus adds the filter. Soft-deleted
data remains stored and readable until compaction.

## Rotating a password

Changing the secret in Infisical does **not** rotate anything: Milvus keeps the old
password. **`admin.sh init` is not enough**; it never changes the password of an
existing user and still reports `Ready`. After a mere secret change LiteLLM would
get the new password at its next recreation and Milvus would reject it.

Rotate one user at a time, in this order. LiteLLM requests for that user fail
between steps 1 and 3. This was derived from the v2.6.27 source and has not been
run against a live instance.

**1. Change the password in Milvus.** Generate a new one (letters and digits only,
for example `openssl rand -hex 32`), but do not save it in Infisical yet. In bash
on the Docker host:

    USER_NAME=litellm_codesearch_ro   # or litellm_codesearch_rw
    read -rsp 'Root password: ' ROOT_PASSWORD; echo
    read -rsp 'Current user password: ' OLD_PASSWORD; echo
    read -rsp 'New user password: ' NEW_PASSWORD; echo
    milvus_as() { # user password path json; secrets travel over stdin
      printf 'header = "Authorization: Bearer %s:%s"\nheader = "Content-Type: application/json"\ndata = "%s"\n' "$1" "$2" "${4//\"/\\\"}" |
        docker exec -i milvus curl -sS --config - -w '\nHTTP %{http_code}\n' "http://localhost:19530/v2/vectordb/$3"
    }
    milvus_as root "$ROOT_PASSWORD" users/update_password "{\"userName\":\"$USER_NAME\",\"password\":\"$OLD_PASSWORD\",\"newPassword\":\"$NEW_PASSWORD\"}"

Continue only on `"code":0`. Even `root` must supply the user's current password.

**2. Update Infisical.** Save the new value as `MILVUS_CODESEARCH_RO_PASSWORD` (or
`..._RW_PASSWORD`) in `/milvus`.

**3. Recreate the LiteLLM container** with a Doco-CD deployment of the `litellm`
stack, then check that it really has the new value (nothing secret is printed;
use `..._RW_TOKEN` for the writer):

    [[ $(docker exec litellm printenv MILVUS_CODESEARCH_RO_TOKEN) == "$USER_NAME:$NEW_PASSWORD" ]] && echo updated || echo STALE

On `STALE` the container was not recreated or got an old value. A restart is not
enough; whether a secret change alone triggers a Doco-CD recreation is unverified.

**4. Verify the new connection.** The first request must return `"code":0`, the
second `HTTP 401`:

    milvus_as "$USER_NAME" "$NEW_PASSWORD" collections/list '{}'
    milvus_as "$USER_NAME" "$OLD_PASSWORD" collections/list '{}'
    unset ROOT_PASSWORD OLD_PASSWORD NEW_PASSWORD; unset -f milvus_as

Then run one search through LiteLLM with a virtual key for an affected alias.

**Current password lost** (for example already overwritten): recover it from the
Infisical version history. Otherwise drop the user as `root` (`users/drop`), make
sure LiteLLM has the new secret (step 3), run `admin.sh init`, which recreates the
user and its role assignment, and repeat go-live gate step 3.

**Root password:** the same applies, as the environment value is used only on first
initialisation. Run step 1 with `USER_NAME=root`, save `MILVUS_ROOT_PASSWORD`, then
recreate the `milvus` stack, because `admin.sh` reads the value from that container.

## Compaction (administrators only)

Run on the Docker host, never on an agent host, with direct Milvus access:

    bash apps/litellm/vector/admin.sh purge codesearch_chunks_v1

It **irreversibly** deletes all entities with `deleted == true`, flushes, and
requests compaction. Disk space is released later by Milvus garbage collection.
Back up first if the data cannot be re-indexed. Nothing schedules this.

## Verification after deployment

In addition to the go-live gate:

- All three containers are healthy; `docker port milvus` prints nothing.
- MinIO's probe is the upstream v2.6.27 form,
  `curl -f http://localhost:9000/minio/health/live`. That the
  `milvusdb/minio` image actually ships `curl` is **unverified** until the first
  deployment; if MinIO never becomes healthy, check this probe first.
- Unauthenticated and default-password (`root:Milvus`) requests are rejected.
- With a writer key: upsert and search succeed. With a reader key on `_ro`:
  search succeeds, upsert is rejected, and so is any use of the read-write alias.
- `milvus-api` is internal, and the two networks have exactly the members above.
- The soft-delete filter hides deleted entities; `purge` removes them.
- Restart the stack and confirm data and users persist.

Volumes `etcd`, `minio` and `milvus` belong together: back them up and restore them
as one set. Never run `docker compose down -v`.
