# Milvus vector backend

Self-hosted Milvus 2.6 standalone (with etcd and MinIO), deployed by Doco-CD as the
`milvus` stack from the official, unmodified images. Clients reach it only through
the LiteLLM pass-through `https://api.s3tupw1zard.dev/milvus/...` with a restricted
virtual key. There are no host ports.

Nothing here has been run against a live Milvus yet. Complete the checks under
"Verification after deployment" before relying on it.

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

The root password is applied only on first initialisation. Changing it, or either
LiteLLM user's password, in Infisical later does not change it in Milvus; rotate it
in Milvus as well.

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

## First deployment

Once all containers are healthy, on the Docker host:

    bash apps/litellm/vector/admin.sh init

## Access model

Index permissions are not a security boundary for Milvus; enforce least privilege
with dedicated Milvus RBAC users.

| LiteLLM store | Milvus user | Privileges per granted collection |
| --- | --- | --- |
| `milvus-codesearch-rw` | `litellm_codesearch_rw` | Search, Query, Insert, Upsert |
| `milvus-codesearch-ro` | `litellm_codesearch_ro` | Search, Query |

Neither user may delete entities or create, change or drop collections. All
collections granted to one user form **one trust domain**: assume that any key with
access to one of them can reach all of them at that user's level. A project or
tenant that must be isolated needs its own Milvus users, passwords and LiteLLM
stores, not just another index.

Never give agents the LiteLLM master key, a proxy-admin key or the Milvus root
password. Proxy-admin keys skip the index permission checks.

The `vector_store_id` values contain hyphens on purpose: Milvus collection names
cannot, so these entries cannot be used to search data through
`/v1/vector_stores`.

## Registering a collection

All steps are administrative.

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

## Compaction (administrators only)

Run on the Docker host, never on an agent host, with direct Milvus access:

    bash apps/litellm/vector/admin.sh purge codesearch_chunks_v1

It **irreversibly** deletes all entities with `deleted == true`, flushes, and
requests compaction. Disk space is released later by Milvus garbage collection.
Back up first if the data cannot be re-indexed. Nothing schedules this.

## Verification after deployment

The direct RBAC checks below are a precondition for issuing any virtual key.

- All three containers are healthy; `docker port milvus` prints nothing.
- Unauthenticated and default-password (`root:Milvus`) requests are rejected.
- With a writer key: upsert and search succeed. With a reader key on `_ro`:
  search succeeds, upsert is rejected, and so is any use of the read-write alias.
- As each LiteLLM user directly in Milvus: delete and drop are rejected, as is
  access to an ungranted collection; the read-only user cannot insert or upsert.
- `milvus-api` is internal, and the two networks have exactly the members above.
- The soft-delete filter hides deleted entities; `purge` removes them.
- Restart the stack and confirm data and users persist.

Volumes `etcd`, `minio` and `milvus` belong together: back them up and restore them
as one set. Never run `docker compose down -v`.
