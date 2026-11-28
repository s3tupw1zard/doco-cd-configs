# LiteLLM agent infrastructure: provisioning runbook

Operator runbook for bringing up the Milvus vector backend behind LiteLLM 1.111.0
and issuing the identities used by Autolearn, review/decision callers, Codesearch
and the skill auto-approver.

**Nothing in this runbook has been run against a live system.** All values are
placeholders. Never commit real values.

## 0. Basis and status

Written against `main` @ `9159601` and these unmerged pull requests:

|Source|State when written|Provides|
|---|---|---|
|#1347 @ `d3c11b4`|open|Qdrant removal|
|#1348 @ `fba930f`|draft|Auxiliary alias guard, restricted-key recipe, marketplace auth|
|#1349 @ `c3669c4`|draft|`docs/litellm/agent-api-contracts.md`|
|#1350 @ `268b335`|draft|Milvus stack, `apps/litellm/vector/` (guide, `admin.sh`), `/milvus` secrets|

`apps/litellm/vector/`, the `milvus` generator and the `/milvus` entries **do not
exist on `main` until #1350 is merged**. Re-check this runbook if any of these
pull requests changes.

Evidence labels used below:

|Label|Meaning|
|---|---|
|`[repo]`|Read in this repository (`main`).|
|`[PR #n]`|Read in that unmerged pull request.|
|`[source]`|Read in the LiteLLM 1.111.0 Python package. Not run, not compared with the container image.|
|`[unverified]`|Assumption or vendor behaviour. Confirm live.|
|`[proposed]`|Recommendation or naming made by this runbook. Not implemented anywhere.|

Placeholders: `<proxy-host>`, `<collection>`, `<alias>`, `<alias>_ro`,
`<probe>`, `<probe-ungranted>`, `<...-user-id>`.

Open questions are listed in section 6. Resolve those marked **blocking** before
the step they block.

## 1. Identities and rights

**No identity below ever receives `LITELLM_MASTER_KEY`.** The master key, the
Milvus root password and `LITELLM_SALT_KEY` stay with the operator and the
services that need them. Never give an agent a proxy-admin key.

|Identity|LiteLLM user|`models`|`allowed_routes`|Vector index grant|
|---|---|---|---|---|
|Autolearn storage|`<autolearn-user-id>`, role `internal_user`|one alias, e.g. `["go-text-embedding-3-small"]`|`["/v1/memory", "/skill-hub"]`|none|
|Autolearn inference|separate key (see Q6)|`["<inference-model-alias>"]`|`["<inference-route>"]`|none|
|Review/decisions|`<review-user-id>`|`["go-jev-1.14"]`|`["/v1/decisions"]`|none|
|Codesearch indexer (RW)|`<codesearch-rw-user-id>`|`["go-qwen3-embedding-8b"]`|`["/v1/embeddings", "/milvus"]`|`<alias>`: `["read", "write"]`|
|Codesearch reader (RO)|`<codesearch-ro-user-id>`|`["go-qwen3-embedding-8b"]`|`["/v1/embeddings", "/milvus"]`|`<alias>_ro`: `["read"]`|
|Skill auto-approver (own service)|`<approver-user-id>`, role `proxy_admin`|one alias|`["/skill-hub/submissions"]` `[proposed]`|none|

Rules:

- `models` is never empty: an empty list allows **all** models. `[source]`
- `allowed_routes` is never omitted for an agent key. Entries match by prefix.
  Do not use `llm_api_routes` or wildcards such as `/v1/*`. `[source]`
- Only a proxy admin can set `allowed_routes` and
  `allowed_vector_store_indexes`. `[source]`
- **The RO key never gets `<alias>`** (the RW alias), only `<alias>_ro`.
- Index permissions are not a security boundary for Milvus. The boundary is the
  dedicated Milvus user behind each vector store. `[PR #1350]`
- All collections granted to one Milvus user form one trust domain. An isolated
  project needs its own Milvus users, passwords and LiteLLM stores. `[PR #1350]`

|Milvus user|LiteLLM store|Privileges per granted collection|
|---|---|---|
|`litellm_codesearch_rw`|`milvus-codesearch-rw`|Search, Query, Insert, Upsert|
|`litellm_codesearch_ro`|`milvus-codesearch-ro`|Search, Query|

Neither may delete entities, or create, change or drop collections. `[PR #1350]`

### Autolearn

- The storage key submits to the Skills Hub; it cannot approve. A non-admin write
  creates a submission, which is published only after approval. `[source]`
- The user must exist with a non-view-only role, otherwise Hub writes answer 403.
  `[source]`
- Memory visibility follows `user_id` **or** `team_id`. Do not assign a team
  unless team-wide reading is intended. `[source]`

### Skill auto-approver

**This service does not exist in this repository or in any pull request listed
above** (Q4). If it is built:

- It runs server-side as its own service, with its own proxy-admin key that no
  agent, agent host or other service can read.
- LiteLLM has no auto-approve setting; the service calls
  `PUT /skill-hub/submissions/{id}/approve`, which requires `PROXY_ADMIN`.
  `[source]`
- Restrict its key with `allowed_routes`. The route restriction applies to all
  roles, admins included. `[source]` That the restricted key can still list,
  read and approve is `[unverified]`.
- A proxy-admin key without that restriction is nearly as powerful as the master
  key, publishes its own Hub writes without review and skips vector index checks.
  `[source]` Never issue it unrestricted.
- Send `expected_revision` with the revision actually reviewed. If omitted it
  counts as `0`. `[source]`
- Treat submission content as untrusted input; do not let it steer the approval
  logic. `[proposed]`

## 2. Secret inventory

Entry format everywhere: `VARIABLE_NAME=value`, one per line. No quotes, no
spaces around `=`. Infisical: project and environment as referenced in
`.doco-cd.main-devnode.yaml`, environment `prod`.

Generators print **new** values on every run. Never use them to replace existing
values, above all `LITELLM_SALT_KEY` and `POSTGRES_PASSWORD`.

### 2.1 `/milvus` `[PR #1350]`

Generator: `bash scripts/generate-secrets.sh milvus` (prints all five), or the
create-only bootstrap `bash scripts/generate-secrets.sh --infisical milvus`
(dry run), then with `--apply`.

|Variable|Consumed by|Notes|
|---|---|---|
|`MILVUS_ROOT_PASSWORD`|Milvus, operator|Applied on first initialisation only|
|`MILVUS_MINIO_ACCESS_KEY`|MinIO, Milvus||
|`MILVUS_MINIO_SECRET_KEY`|MinIO, Milvus||
|`MILVUS_CODESEARCH_RW_PASSWORD`|LiteLLM|Becomes `MILVUS_CODESEARCH_RW_TOKEN` in Compose|
|`MILVUS_CODESEARCH_RO_PASSWORD`|LiteLLM|Becomes `MILVUS_CODESEARCH_RO_TOKEN` in Compose|

Changing a password in Infisical later does not change it in Milvus. Rotate both.

### 2.2 `/litellm` `[repo]`

|Variable|Source|
|---|---|
|`LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY`, `POSTGRES_PASSWORD`|`generate-secrets.sh litellm`, or bootstrap with `--fresh`. **Existing installation: reuse, do not generate.**|
|`UI_PASSWORD`|Bootstrap with `--fresh` only (the shell generator does not print it); otherwise enter manually|
|`OPENCODE_GO_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`|Manual, issued by the provider|
|`GENERIC_CLIENT_ID`, `GENERIC_CLIENT_SECRET`|Manual, from the OIDC provider|
|`GENERIC_AUTHORIZATION_ENDPOINT`, `GENERIC_TOKEN_ENDPOINT`, `GENERIC_USERINFO_ENDPOINT`, `PROXY_BASE_URL`, `SEARXNG_API_BASE`, `UI_USERNAME`|Non-secret defaults created by the bootstrap|

Manual values: `bash scripts/generate-secrets.sh --infisical litellm --apply --prompt`.

### 2.3 Virtual keys (manual, `/key/generate`)

No script generates these. They are created through the LiteLLM admin API in
step 7 of section 3. The variable names are `[proposed]`, and **no Infisical path
is defined for them** (Q5). Doco-CD must not be able to read them unless a stack
it deploys consumes them.

|Variable|Identity|
|---|---|
|`AUTOLEARN_STORAGE_KEY`|Autolearn storage|
|`AUTOLEARN_INFERENCE_KEY`|Autolearn inference|
|`REVIEW_DECISIONS_KEY`|Review/decisions|
|`CODESEARCH_RW_KEY`|Codesearch indexer|
|`CODESEARCH_RO_KEY`|Codesearch reader|
|`SKILL_APPROVER_ADMIN_KEY`|Auto-approver service only|

### 2.4 Removed with Qdrant `[PR #1347]`

`QDRANT_API_KEY`, its generator case and its bootstrap entry (see section 4).

## 3. Sequence and gates

Do not start a step before the previous gate passes. Merging to `main` deploys
automatically.

|Step|Action|Gate to continue|
|---|---|---|
|1|Review and test pull requests, settle merge order|Q1 to Q3 answered|
|2|Network, secrets, host capacity (**before** merging #1350)|All three confirmed|
|3|Merge #1350; Doco-CD deploys|All containers healthy|
|4|`admin.sh init`|Both Milvus users ready|
|5|Probe collections and direct Milvus RBAC checks|Every forbidden operation rejected|
|6|Create real collection, grant, register via `/v1/indexes`|Both aliases listed|
|7|Issue keys|Key properties match section 1|
|8|Smoke tests|All pass|
|9|Enable Autolearn and Codesearch live||

### Step 1: pull requests

- #1348 should be merged and deployed before any auxiliary-alias key is issued:
  on `main` the guard does not restrict which endpoint an auxiliary alias serves
  and does not strip caller-supplied upstream fields. `[repo]` `[PR #1348]`
  Test it on a staging proxy first; it is not live-tested.
- Conflicts (checked with `git merge-tree` on the commits in section 0):
  - #1350 with #1347: `README.md`, `scripts/bootstrap-infisical.py`,
    `scripts/generate-secrets.sh`.
  - #1350 with #1348: `apps/litellm/compose.litellm.yaml`. Choose a new
    `config-revision` label value covering both.
  - #1347 with #1348: none.
- After resolving conflicts, keep `milvus` and drop `qdrant` in both scripts.

### Step 2: prerequisites for #1350

On the Docker host:

```sh
docker network create --internal milvus-api
```

Secrets, from a checkout of the #1350 branch (private terminal,
`INFISICAL_DOMAIN` set, temporary provisioning token):

```sh
bash scripts/generate-secrets.sh --infisical milvus
bash scripts/generate-secrets.sh --infisical milvus --apply
```

Grant the Doco-CD identity read access to `/milvus` (section 4) and revoke the
provisioning token.

Capacity: container limits are Milvus 8 GB / 4 CPUs, MinIO 2 GB / 1 CPU, etcd
1 GB / 1 CPU, in addition to what the host already runs. `[PR #1350]`

The `litellm` stack depends on the network and the secrets; its redeployment
fails without them. Back up the LiteLLM database before merging.

### Step 3: merge and deploy

Merge #1350. Doco-CD polls `main` every 300 seconds. `[repo]` Do not start a
second Compose project by hand.

### Step 4: initialise Milvus users

On the Docker host, from an up-to-date checkout of `main`:

```sh
bash apps/litellm/vector/admin.sh init
```

`init` reads the user passwords from the running `litellm` container and the root
password from the `milvus` container. It does not change the password of a user
that already exists. `[PR #1350]` Never run it from an agent host.

### Step 5: direct Milvus RBAC checks

**No virtual key is issued before this passes.** Use disposable, empty probe
collections only, never real data: a check that wrongly succeeds is destructive.

1. As `root`, create `<probe>` and `<probe-ungranted>` in database `default`.
2. `bash apps/litellm/vector/admin.sh grant <probe>`
3. Run the calls in section 5.5 as each Milvus user, directly against Milvus.

Required results:

|Operation|`litellm_codesearch_rw`|`litellm_codesearch_ro`|
|---|---|---|
|search, query on `<probe>`|succeeds|succeeds|
|insert, upsert on `<probe>`|**succeeds**|**rejected**|
|entity delete on `<probe>`|**rejected**|**rejected**|
|drop `<probe>`|**rejected**|**rejected**|
|create a collection|**rejected**|**rejected**|
|any access to `<probe-ungranted>`|**rejected**|**rejected**|

If anything marked rejected succeeds: stop, issue no keys, remove the privilege
and repeat. Drop both probe collections as `root` afterwards.

### Step 6: real collection and index registration

1. As `root`, create `<collection>` in `default` with a globally unique name,
   its index and load state, and a `Bool` field `deleted`. The rest of the schema
   is not defined yet (Q7). Measure the embedding dimension from a real response
   first.
2. `bash apps/litellm/vector/admin.sh grant <collection>`
3. Register both aliases with the master key (private operator terminal):

```sh
read -rsp "LiteLLM master key: " ADMIN_KEY; echo
curl -sS https://<proxy-host>/v1/indexes \
  -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
  -H 'Content-Type: application/json' \
  -d '{"index_name":"<alias>","litellm_params":{"vector_store_index":"<collection>","vector_store_name":"milvus-codesearch-rw"}}'
curl -sS https://<proxy-host>/v1/indexes \
  -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
  -H 'Content-Type: application/json' \
  -d '{"index_name":"<alias>_ro","litellm_params":{"vector_store_index":"<collection>","vector_store_name":"milvus-codesearch-ro"}}'
```

Indexes live in the LiteLLM database. The running proxy picks them up on its
periodic reload. `[PR #1350]`

### Step 7: issue keys

Create users first. **Always send `"auto_create_key": false`**: the default
creates an additional key on `/user/new`. `[source]`

```sh
admin_post() {
  curl -sS --fail-with-body "https://<proxy-host>$1" \
    -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
    -H 'Content-Type: application/json' -d "$2"
}

admin_post /user/new '{"user_id":"<autolearn-user-id>","user_role":"internal_user","auto_create_key":false}'
```

Repeat `/user/new` for the other `<...-user-id>` values in section 1.

Each command below prints one `VARIABLE_NAME=value` line. Store it directly; do
not redirect it into a file in the repository.

```sh
admin_post /key/generate '{"key_alias":"autolearn-storage","user_id":"<autolearn-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/v1/memory","/skill-hub"]}' | jq -r '"AUTOLEARN_STORAGE_KEY=" + .key'

admin_post /key/generate '{"key_alias":"autolearn-inference","user_id":"<autolearn-user-id>","models":["<inference-model-alias>"],"allowed_routes":["<inference-route>"]}' | jq -r '"AUTOLEARN_INFERENCE_KEY=" + .key'

admin_post /key/generate '{"key_alias":"review-decisions","user_id":"<review-user-id>","models":["go-jev-1.14"],"allowed_routes":["/v1/decisions"]}' | jq -r '"REVIEW_DECISIONS_KEY=" + .key'

admin_post /key/generate '{"key_alias":"codesearch-rw","user_id":"<codesearch-rw-user-id>","models":["go-qwen3-embedding-8b"],"allowed_routes":["/v1/embeddings","/milvus"],"allowed_vector_store_indexes":[{"index_name":"<alias>","index_permissions":["read","write"]}]}' | jq -r '"CODESEARCH_RW_KEY=" + .key'

admin_post /key/generate '{"key_alias":"codesearch-ro","user_id":"<codesearch-ro-user-id>","models":["go-qwen3-embedding-8b"],"allowed_routes":["/v1/embeddings","/milvus"],"allowed_vector_store_indexes":[{"index_name":"<alias>_ro","index_permissions":["read"]}]}' | jq -r '"CODESEARCH_RO_KEY=" + .key'
```

Only when the approver service exists (Q4):

```sh
admin_post /user/new '{"user_id":"<approver-user-id>","user_role":"proxy_admin","auto_create_key":false}'
admin_post /key/generate '{"key_alias":"skill-approver","user_id":"<approver-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/skill-hub/submissions"]}' | jq -r '"SKILL_APPROVER_ADMIN_KEY=" + .key'
```

Then `unset ADMIN_KEY`.

The top-level `allowed_vector_store_indexes` field is stored in key metadata,
which is where the permission check reads it. `[source]`

If a key is wrong or exposed, block or delete it (`/key/block`, `/key/delete`)
and issue a new one.

### Steps 8 and 9

Run section 5.8. Enable Autolearn and Codesearch against production only after
every smoke test passes and Q8 (request content in spend logs) is accepted.

Client obligations: filter secrets and personal data before sending memory,
skills or embeddings; the embedding models are listed without zero data
retention `[unverified]`. Codesearch never sends `dbName` or partition fields,
sets `deleted` on every entity, filters `deleted == false` on every search and
query, checks `deleted` on `get` results, and never hard-deletes. Milvus reports
many errors as HTTP 200 with a non-zero `code`. `[PR #1350]` `[PR #1349]`

## 4. Doco-CD and Infisical permissions

Secrets are read by the Doco-CD machine identity, configured through
`SECRET_PROVIDER_CLIENT_ID` / `SECRET_PROVIDER_CLIENT_SECRET`. Both controllers
use these variables; whether they are one identity must be checked in Infisical
(Q9). Permissions live in Infisical and cannot be verified from this repository.

**Read only**, environment `prod`:

|Path|Needed by stack|
|---|---|
|`/traefik`|`traefik`|
|`/doco-cd`|controller stacks (both targets)|
|`/searxng`|`searxng`|
|`/crawl4ai`|`crawl4ai`, `morphic`|
|`/litellm`|`litellm`|
|`/milvus`|`milvus`, `litellm` (RW/RO passwords) `[PR #1350]`|
|`/morphic`|`morphic`|

- Doco-CD gets no create, update or delete rights.
- Provisioning uses a separate temporary identity with list and create rights,
  revoked after use. `[repo]`
- No Autolearn, Codesearch, review or approver workload gets read access to
  `/litellm` or `/milvus`.
- The approver service reads only the path that holds its own key (Q5).

### After Qdrant removal

Only after #1347 is merged:

1. If `litellm-vector` is running, remove it in a controlled way. Doco-CD uses
   `remove_orphans: false`, so do not assume the merge stops it. #1347 records an
   operator approval to remove this one stack **including its volume**, because it
   holds no data. Confirm the project name and that it is empty first
   (`docker compose ls`, `docker volume ls`). The approval covers nothing else;
   never use `down -v` on `litellm` or `milvus`.
2. Delete `QDRANT_API_KEY` and its folder in Infisical.
3. Revoke Doco-CD read access to the Qdrant path. The repository names two
   paths: `/litellm/qdrant` (`.doco-cd.main-devnode.yaml`) and `/qdrant`
   (READMEs and bootstrap) (Q10). Check **both**. If access to `/litellm` includes
   subfolders, deleting the subfolder is what ends access `[unverified]`.

## 5. Checks per step

### 5.1 Already verified (offline, not on a live system)

|What|How|
|---|---|
|#1347: 11 tests pass, YAML parses, scripts pass syntax checks|Reported in the PR; not re-run for this runbook|
|#1348: 23 tests pass; guard behaviour against a local proxy and mock upstream|Reported in the PR; not re-run|
|#1350: 25 offline tests pass, including `docker compose config`|Reported in the PR; not re-run|
|Merge conflicts in step 1|`git merge-tree`, run for this runbook|
|Key fields, admin-only grants, `/milvus` read and write operations, `/v1/indexes` admin-only, route restriction applies to admins|Read in the 1.111.0 package source|

Offline tests to re-run after conflict resolution:

```sh
python3 -m unittest discover -s apps/litellm/tests
bash -n scripts/generate-secrets.sh
bash -n apps/litellm/vector/admin.sh   # exists with #1350
python3 -m py_compile scripts/bootstrap-infisical.py
```

Expected: all tests `OK`, no output from the other commands.

### Verifiable only live (5.2 to 5.8)

None of the following has been run.

### 5.2 Prerequisites

|Command|Expected|
|---|---|
|`docker network inspect milvus-api --format '{{.Internal}}'`|`true`|
|`bash scripts/generate-secrets.sh --infisical milvus` (after apply)|five `Keep /milvus/...` lines|
|`docker info --format '{{.NCPU}} {{.MemTotal}}'` and `free -h`|headroom for 11 GB of limits|

### 5.3 Deployment

|Command|Expected|
|---|---|
|`docker inspect -f '{{.Name}} {{.State.Health.Status}}' milvus milvus-etcd milvus-minio`|all `healthy`|
|`docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' litellm`|`running`, restarted after the merge|
|`docker port milvus`|no output|
|`docker network inspect milvus-api -f '{{range .Containers}}{{.Name}} {{end}}'`|only `litellm` and `milvus`|
|`docker network inspect milvus_milvus_backend -f '{{range .Containers}}{{.Name}} {{end}}'`|only `milvus`, `milvus-etcd`, `milvus-minio`. The network name depends on the Compose project `[unverified]`|
|`curl -sS https://<proxy-host>/health/liveliness`|HTTP 200|

Unauthenticated and default-password requests must be rejected (non-zero `code`):

```sh
docker exec milvus curl -sS -H 'Content-Type: application/json' -d '{}' \
  http://localhost:19530/v2/vectordb/collections/list
docker exec milvus curl -sS -H 'Content-Type: application/json' -H 'Authorization: Bearer root:Milvus' -d '{}' \
  http://localhost:19530/v2/vectordb/collections/list
```

### 5.4 `admin.sh init`

Expected output: `Ready: litellm_codesearch_rw` and
`Ready: litellm_codesearch_ro`. A second run succeeds as well.

### 5.5 RBAC calls

Request shapes follow the Milvus v2 REST API and are `[unverified]`. The helper
keeps the password out of process arguments, like `admin.sh` does. It expects a
password without `"` or `\`, which holds for the generated hex passwords.

```sh
read -rsp "Password of the Milvus user under test: " PW; echo
as_user() { # user path json
  local body
  body=$(printf '%s' "$3" | sed 's/\\/\\\\/g; s/"/\\"/g')
  printf 'header = "Authorization: Bearer %s:%s"\nheader = "Content-Type: application/json"\ndata = "%s"\n' "$1" "$PW" "$body" |
    docker exec -i milvus curl -sS --config - "http://localhost:19530/v2/vectordb/$2"
  echo
}
```

Example with a probe collection of dimension 4, run once per user (`<user>`):

```sh
as_user <user> entities/query    '{"collectionName":"<probe>","filter":"id >= 0","limit":1}'
as_user <user> entities/search   '{"collectionName":"<probe>","data":[[0.1,0.2,0.3,0.4]],"limit":1}'
as_user <user> entities/insert   '{"collectionName":"<probe>","data":[{"id":1,"vector":[0.1,0.2,0.3,0.4]}]}'
as_user <user> entities/upsert   '{"collectionName":"<probe>","data":[{"id":1,"vector":[0.1,0.2,0.3,0.4]}]}'
as_user <user> entities/delete   '{"collectionName":"<probe>","filter":"id == 1"}'
as_user <user> collections/drop  '{"collectionName":"<probe>"}'
as_user <user> collections/create '{"collectionName":"<probe>_forbidden","dimension":4}'
as_user <user> entities/query    '{"collectionName":"<probe-ungranted>","filter":"id >= 0","limit":1}'
unset PW
```

Success is `"code":0`. A rejection counts only if the message names a permission
problem; a schema or syntax error proves nothing. Expected results: table in
step 5.

### 5.6 Index registration

`GET https://<proxy-host>/v1/indexes` with the master key lists `<alias>` on
`milvus-codesearch-rw` and `<alias>_ro` on `milvus-codesearch-ro`, both pointing
to `<collection>`.

### 5.7 Keys

`GET https://<proxy-host>/key/info?key=<key-hash>` with the master key (use the
hash, not the key, so that the key does not appear in URLs or logs). Expected:
`user_id`, `models`, `allowed_routes` and, for Codesearch,
`metadata.allowed_vector_store_indexes` exactly as in section 1.

### 5.8 Smoke tests

Auxiliary aliases (uses a temporary key holding the three auxiliary aliases and
the routes `/v1/embeddings` and `/v1/decisions`, see #1348's README; delete it
afterwards):

```sh
python3 apps/litellm/tests/smoke_go_auxiliary.py https://<proxy-host>
# With #1348:
python3 apps/litellm/tests/smoke_go_auxiliary.py https://<proxy-host> --negative --guard-key
```

Expected: both embedding dimensions and a decision probability printed, guard
cases `400`, foreign model `401/403`, no `NOT TESTED` lines. `--guard-key` asks
for a second temporary key **without** `allowed_routes`, whose models are the
three auxiliary aliases and `go-glm-5.3-flash`. Delete it immediately.
`[PR #1348]`

Per identity (synthetic data only):

|Key|Call|Expected|
|---|---|---|
|every agent key|`GET /key/list`|rejected (401/403)|
|Autolearn storage|`POST`, `GET`, `DELETE /v1/memory/...`|succeed|
|Autolearn storage|`POST /v1/embeddings`|rejected|
|Autolearn storage|`POST /skill-hub/skills/upload` with a test ZIP|creates a pending submission, not published|
|Autolearn storage|`PUT /skill-hub/submissions/{id}/approve`|rejected (403)|
|Autolearn inference|one call on `<inference-route>`; `GET /v1/memory`|succeeds; rejected|
|Review/decisions|`POST /v1/decisions`; `POST /v1/embeddings`|succeeds; rejected|
|Codesearch RW|upsert, search on `<alias>`|succeed|
|Codesearch RW|`POST /milvus/v2/vectordb/entities/delete`|rejected|
|Codesearch RO|search on `<alias>_ro`|succeeds|
|Codesearch RO|upsert on `<alias>_ro`; any call using `<alias>`|rejected (403)|
|approver|list and approve the test submission|succeed; reject it instead if it must not be published|
|approver|`GET /key/list`; `POST /v1/embeddings`|rejected|

`/milvus` calls go to `https://<proxy-host>/milvus/v2/vectordb/entities/<op>`
with the alias as `collectionName`.

Also confirm:

- Searches with `"filter": "deleted == false"` hide a soft-deleted entity.
- Data and Milvus users persist across a stack restart.
- Volumes `etcd`, `minio` and `milvus` are backed up and restored as one set.
- `admin.sh purge <collection>` (irreversible) removes soft-deleted entities;
  test it on a probe collection.
- Without a key, `/public/skill_hub` is empty (with #1348).
- Remove all test memories, test skills, probe data and temporary keys.

## 6. Open questions

|ID|Question|Blocks|
|---|---|---|
|Q1|Network, secrets and capacity must exist **before** #1350 is merged (#1350: merging deploys, `litellm` redeployment fails otherwise). A sequence of "merge, then prerequisites" would break the proxy. This runbook puts prerequisites first. Confirmed?|**blocking**, step 2|
|Q2|Merge order of #1347, #1348 and #1350 is not decided. Who resolves the conflicts?|**blocking**, step 3|
|Q3|"insert, upsert, delete and drop must fail" cannot hold for the RW user: #1350 grants it Insert and Upsert, and indexing needs them. This runbook requires all four to fail for RO, and delete and drop to fail for RW. Confirmed?|**blocking**, step 5|
|Q4|The auto-approver has no code, deployment, secret path or generator. #1349 says a **human** admin approves submissions. Is automatic approval wanted, and by which rules?|**blocking** for the approver|
|Q5|Where are the virtual keys stored (Infisical path per consumer), and which machine identity reads each?|**blocking**, step 7|
|Q6|Which models and routes does the Autolearn inference key need? `go-*` chat aliases also require a session header and are limited to personal coding traffic. Is "review/decisions" one identity separate from it, as assumed here? The storage key lists one alias only because an empty list would allow all models.|**blocking** for the inference key|
|Q7|Collection name, alias names, schema, vector field and dimension are undefined. #1350 uses `codesearch_chunks`, `codesearch_chunks_ro`, `codesearch_chunks_v1` as examples; #1349 marks them pending.|**blocking**, step 6|
|Q8|`store_prompts_in_spend_logs: true` and `turn_off_message_logging: true` are both set. Whether memory, embedding or decision content is retained was not checked.|step 9|
|Q9|Is there one Doco-CD machine identity or two, and what can it read today? The root README's folder list omits `/traefik`.|section 4|
|Q10|Which Qdrant path exists in Infisical: `/litellm/qdrant`, `/qdrant`, or both?|section 4|
