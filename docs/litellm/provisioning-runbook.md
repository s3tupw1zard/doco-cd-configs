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
|#1347 @ `114cadb`|open|Qdrant teardown, stage 1 (arms Doco-CD destruction)|
|#1352 @ `99f1385`|draft, based on #1347's branch|Qdrant teardown, stage 2 (removes the stack entry)|
|#1348 @ `c8af905`|draft|Auxiliary alias guard, restricted-key recipe, marketplace auth|
|#1349 @ `df02007`|draft|`docs/litellm/agent-api-contracts.md`|
|#1350 @ `b0a0ad8`|draft|Milvus stack, `apps/litellm/vector/` (guide, `admin.sh`), `/milvus` secrets|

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

Placeholders: `<proxy-host>`, `<...-user-id>`, `<key-hash>`, `<canary>`.

Open questions are listed in section 6. Resolve them before the step they block.

## 1. Identities and rights

**No identity below ever receives `LITELLM_MASTER_KEY`.** The master key, the
Milvus root password and `LITELLM_SALT_KEY` stay with the operator and the
services that need them. Never give an agent a proxy-admin key.

|Identity|LiteLLM user|`models`|`allowed_routes`|Vector index grant|
|---|---|---|---|---|
|Autolearn storage (and Skills Hub submitter)|`<autolearn-user-id>`, role `internal_user`|`["go-text-embedding-3-small"]`, only so that the list is not empty|`["/v1/memory", "/skill-hub"]`|none|
|Autolearn inference (also covers review and decisions)|`<autolearn-inference-user-id>` `[proposed]`|`["go-jev-1.14"]`|`["/v1/decisions"]`, optionally plus `"/v1/systemone"`|none|
|Codesearch (RW)|`<codesearch-rw-user-id>`|`["go-qwen3-embedding-8b"]`|`["/v1/embeddings", "/milvus"]`|`codesearch_chunks`: `["read", "write"]`|
|Separate read-only consumer (RO), only if one exists|`<codesearch-ro-user-id>`|`["go-qwen3-embedding-8b"]`|`["/v1/embeddings", "/milvus"]`|`codesearch_chunks_ro`: `["read"]`|
|Skill auto-approver (own service)|`<approver-user-id>`, role `proxy_admin`|one alias|`["/skill-hub/submissions"]` `[proposed]`|none|

Rules:

- `models` is never empty: an empty list allows **all** models. `[source]`
- `allowed_routes` is never omitted for an agent key. Entries match by prefix.
  Do not use `llm_api_routes` or wildcards such as `/v1/*`. `[source]`
- Only a proxy admin can set `allowed_routes` and
  `allowed_vector_store_indexes`. `[source]`
- Every key issued from this runbook carries
  `"metadata": {"store_prompts_in_spend_logs": false}` (see "Spend logs").
- **A read-only consumer never gets `codesearch_chunks`** (the RW alias), only
  `codesearch_chunks_ro`.
- Index permissions are not a security boundary for Milvus. The boundary is the
  dedicated Milvus user behind each vector store. `[PR #1350]`

> **Warning: project and worktree separation is a filter, NOT an access
> boundary.** All projects share one collection (`codesearch_chunks_v1`).
> Whoever holds a Codesearch key can read **every namespace**, and with the RW key
> can also overwrite or soft-delete every namespace. Separate keys per project
> require **one collection per project** with an identical schema, each with its
> own alias and grant. For real isolation each project also needs its own Milvus
> users, passwords and LiteLLM stores, because all collections granted to one
> Milvus user form one trust domain. `[PR #1350]` Do not index code into the
> shared collection that any key holder must not see.

|Milvus user|LiteLLM store|Privileges per granted collection|
|---|---|---|
|`litellm_codesearch_rw`|`milvus-codesearch-rw`|Search, Query, Insert, Upsert|
|`litellm_codesearch_ro`|`milvus-codesearch-ro`|Search, Query|

Neither may delete entities, or create, change or drop collections. Both also get
what Milvus's `public` role gives every user (describe collections, list aliases,
index details, manage their own user). `[PR #1350]`

### Autolearn

- The storage identity is a **dedicated submitter identity**, never a shared team
  key: no other key carries `<autolearn-user-id>`, and it has no `team_id`. The
  approval rule below depends on this.
- The inference key has no embeddings and no chat completions. The agent calls the
  **alias** `go-jev-1.14`, not an upstream model name.
- `GET /v1/models` or `/model/info` are added to the inference key's
  `allowed_routes` only if approved for a capability check. Default: not added.
- No separate review or decision key exists.
- The storage key submits to the Skills Hub; it cannot approve. A non-admin write
  creates a submission, which is published only after approval. `[source]`
- The user must exist with a non-view-only role, otherwise Hub writes answer 403.
  `[source]`
- Memory visibility follows `user_id` **or** `team_id`. `[source]`

### Skill approval rule

This is a working rule. **No code in this repository or in the listed pull
requests implements it.**

A submission is approved automatically only if **all** of these hold:

1. `submitted_by` is the dedicated Autolearn submitter identity.
2. The content is unchanged since submission. Approval is sent with
   `expected_revision` set to the revision that was checked; an update in between
   answers `409` and nothing is approved. Until Q11 is answered, also require
   `revision` to be `0` (never edited).
3. The skill is on the allowlist of managed skills.
4. The submission is Markdown only (inspect the archive, not just the proposal).
5. The hash and duplicate check passes.
6. No hard exclusion applies: binaries, policy files, `AGENTS.md`, or
   instructions to circumvent rules.

Everything else stays pending for a human decision. The approver uses its own
admin key. #1349 still says a human admin approves; this rule is the narrow
exception and #1349 should be updated to match.

If the approver service is built:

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
- Always send `expected_revision`. If omitted it counts as `0`. `[source]`
- Treat submission content as untrusted input; do not let it steer the approval
  logic. `[proposed]`

### Spend logs

Two measures, both required:

|Measure|Where|State|
|---|---|---|
|`general_settings.store_prompts_in_spend_logs: false`|proxy config, global|**Not in any listed pull request**; `main` and all of them set `true` (Q8)|
|`"metadata": {"store_prompts_in_spend_logs": false}`|every issued key (defense in depth)|step 7|

- The key setting wins over the global setting, including a global `true`.
  `[source]`
- The global setting alone can be overridden: the environment variable
  `STORE_PROMPTS_IN_SPEND_LOGS=true` re-enables storage, and settings stored in
  the database or set in the admin UI can differ from `config.yaml`. `[source]`
- `/key/update` calls that send `metadata` must include the field again.
  `[unverified]`
- Neither measure removes rows already written while storage was on.

**Residual limit: spend logs are not anonymous and not content-free by
guarantee.** With prompt storage off, `LiteLLM_SpendLogs` still holds metadata,
including the **key owner's e-mail** (`metadata.user_api_key_user_email`) and the
**requester IP** (`requester_ip_address`), plus key hash and alias, user and team
IDs, user agent, model, token counts, spend and timestamps. `[source]`
Client-supplied identifiers such as end user, request tags, `spend_logs_metadata`
and session ID are stored too, so clients must never put content into them. Error
messages and tracebacks are redacted by pattern only and may still echo input.
`[source]` Other log destinations (container logs, callbacks) are not covered.

Possible reductions, neither decided: create service users without an e-mail
address; `general_settings.disable_requester_ip_address_logging: true`.
`[proposed]` `[source]`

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

**Changing a password in Infisical alone rotates nothing in Milvus**, and
`admin.sh init` does not help. Follow "Rotating a password" in
`apps/litellm/vector/README.md`. `[PR #1350]`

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
step 7 of section 3. Variable names and paths are `[proposed]`.

|Infisical path (`prod`)|Variables|Read access|
|---|---|---|
|`/litellm/agents/autolearn`|`AUTOLEARN_STORAGE_KEY`, `AUTOLEARN_INFERENCE_KEY`|Autolearn machine identity only|
|`/litellm/agents/codesearch-indexer`|`CODESEARCH_RW_KEY`|Codesearch machine identity only|
|`/litellm/agents/codesearch-reader`|`CODESEARCH_RO_KEY`|Read-only consumer's identity only (if one exists)|
|`/litellm/agents/skill-approver`|`SKILL_APPROVER_ADMIN_KEY`|Approver service identity only|

- One machine identity per consumer, **read only**, on exactly its own path.
- `scripts/bootstrap-infisical.py` creates top-level folders only, so create these
  folders manually. `[repo]`
- **Gate before storing any key:** confirm in Infisical that the Doco-CD
  identity's access to `/litellm`, and any other grant, does **not** include
  subfolders. Otherwise Doco-CD can read agent and admin keys. If that cannot be
  ensured, use a top-level tree `/agents/<consumer>` instead. `[unverified]`

### 2.4 Removed with Qdrant `[PR #1347]`

`QDRANT_API_KEY`, its generator case and its bootstrap entry. The Infisical value
is deleted only after stage 2 (section 4).

## 3. Sequence and gates

Merge order: **#1348, then #1350, then #1347** (then #1352). Do not start a step
before the previous gate passes. Merging to `main` deploys automatically.

|Step|Action|Gate to continue|
|---|---|---|
|1|Test #1348 on staging, merge it|Deployed and healthy|
|2|Network, secrets, host capacity (**before** merging #1350)|All three confirmed|
|3|Rebase and merge #1350; Doco-CD deploys|All containers healthy; no keys, no aliases yet|
|4|`admin.sh init`|Both Milvus users ready|
|5|Go-live gate: prove RBAC directly against Milvus|Every forbidden operation rejected|
|6|Create real collection, grant, register via `/v1/indexes`|Alias listed|
|7|Spend logs off, issue keys|Key properties match section 1|
|8|Smoke tests and spend-log check|All pass|
|9|Enable Autolearn and Codesearch live||

#1347 and #1352 (Qdrant teardown) follow #1350, see section 4.

### Rebasing and conflicts

- After each merge the following pull request's branch is rebased, by its owning
  work session, on the coordinator's instruction.
- Conflicts are resolved by the work session that owns the just-merged pull
  request, not by the reviewer (see Q2a).
- Conflicts found with `git merge-tree` on the commits in section 0:
  - #1348 with #1350: `apps/litellm/compose.litellm.yaml`.
  - #1350 with #1347 and with #1352: `README.md`,
    `scripts/bootstrap-infisical.py`, `scripts/generate-secrets.sh`. Keep
    `milvus`, drop `qdrant`.
  - #1348 with #1347 and #1352: none.
- `config-revision` after #1348 and #1350 is **one combined value**, for example
  `go-auxiliary-v2-milvus-vector-v1` `[proposed]`. Keeping either side's value
  alone can leave the LiteLLM container with stale configuration.

### Step 1: #1348

On `main` the guard does not restrict which endpoint an auxiliary alias serves and
does not strip caller-supplied upstream fields. `[repo]` `[PR #1348]` #1348 is not
live-tested: test it on a staging proxy before merging. Issue no auxiliary-alias
key before it is deployed.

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
second Compose project by hand. **Issue no virtual key with Milvus index
permissions and register no index alias until step 5 has passed.** `[PR #1350]`

### Step 4: initialise Milvus users

On the Docker host, from an up-to-date checkout of `main`:

```sh
bash apps/litellm/vector/admin.sh init
```

`init` reads the user passwords from the running `litellm` container and the root
password from the `milvus` container. It is safe to repeat and never changes the
password of an existing user. `[PR #1350]` Never run it from an agent host.

### Step 5: go-live gate (RBAC directly against Milvus)

Follow "Go-live gate", step 3, in `apps/litellm/vector/README.md` `[PR #1350]`.
It creates the throwaway collection `rbac_check`, grants it, checks the exact
rights, runs the read-only user's calls and cleans up (`admin.sh revoke`, drop).
Do the additional checks in section 5.5 **before** its revoke and drop.

Required results:

|Operation|`litellm_codesearch_rw`|`litellm_codesearch_ro`|
|---|---|---|
|search, query on the granted collection|succeeds|succeeds|
|insert, upsert|**succeeds**|**rejected**|
|entity delete|**rejected**|**rejected**|
|drop collection|**rejected**|**rejected**|
|create collection|**rejected**|**rejected**|
|read of an ungranted collection|**rejected**|**rejected**|

If anything marked rejected succeeds, or fails for another reason: stop, issue no
keys, fix and repeat. Repeat this gate after every Milvus image update, metadata
restore or manual RBAC change. `[PR #1350]`

### Step 6: real collection and index registration

Before creating the collection, measure the embedding dimension from a real
response, with a temporary auxiliary key that has no Milvus rights (section 5.8,
add `--dimensions go-qwen3-embedding-8b=4096`).

|Property|Value|
|---|---|
|Database, collection|`default`, `codesearch_chunks_v1`|
|Alias|`codesearch_chunks` (RW store)|
|Vector field (`annsField`)|`embedding`, dimension `4096` (Qwen3-Embedding-8B)|
|`chunk_uid`|`VARCHAR`; contains namespace and generation|
|`deleted`|`Bool`|

- A model with a different dimension needs its **own collection**. `model_fp` only
  prevents mixing vectors of the same dimension.
- The remaining schema, index and metric type are not defined here (Q7a).

1. As `root`, create `codesearch_chunks_v1`, its index and load state.
2. `bash apps/litellm/vector/admin.sh grant codesearch_chunks_v1`
3. Register the alias with the master key (private operator terminal). For
   Codesearch itself, register **only the RW alias**:

```sh
read -rsp "LiteLLM master key: " ADMIN_KEY; echo
curl -sS https://<proxy-host>/v1/indexes \
  -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
  -H 'Content-Type: application/json' \
  -d '{"index_name":"codesearch_chunks","litellm_params":{"vector_store_index":"codesearch_chunks_v1","vector_store_name":"milvus-codesearch-rw"}}'
```

Only if a separate read-only consumer exists:

```sh
curl -sS https://<proxy-host>/v1/indexes \
  -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
  -H 'Content-Type: application/json' \
  -d '{"index_name":"codesearch_chunks_ro","litellm_params":{"vector_store_index":"codesearch_chunks_v1","vector_store_name":"milvus-codesearch-ro"}}'
```

Indexes live in the LiteLLM database. The running proxy picks them up on its
periodic reload. `[PR #1350]`

### Step 7: spend logs and keys

First deploy the global `store_prompts_in_spend_logs: false` (separate change,
Q8). Complete the subfolder gate in section 2.3.

Create users. **Always send `"auto_create_key": false`**: the default creates an
additional key on `/user/new`. `[source]`

```sh
admin_post() {
  curl -sS --fail-with-body "https://<proxy-host>$1" \
    -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
    -H 'Content-Type: application/json' -d "$2"
}

admin_post /user/new '{"user_id":"<autolearn-user-id>","user_role":"internal_user","auto_create_key":false}'
```

Repeat `/user/new` for the other `<...-user-id>` values in section 1.

Each command below prints one `VARIABLE_NAME=value` line. Store it directly in its
path from section 2.3; do not redirect it into a file in the repository.

```sh
admin_post /key/generate '{"key_alias":"autolearn-storage","user_id":"<autolearn-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/v1/memory","/skill-hub"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -r '"AUTOLEARN_STORAGE_KEY=" + .key'

admin_post /key/generate '{"key_alias":"autolearn-inference","user_id":"<autolearn-inference-user-id>","models":["go-jev-1.14"],"allowed_routes":["/v1/decisions"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -r '"AUTOLEARN_INFERENCE_KEY=" + .key'

admin_post /key/generate '{"key_alias":"codesearch-rw","user_id":"<codesearch-rw-user-id>","models":["go-qwen3-embedding-8b"],"allowed_routes":["/v1/embeddings","/milvus"],"allowed_vector_store_indexes":[{"index_name":"codesearch_chunks","index_permissions":["read","write"]}],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -r '"CODESEARCH_RW_KEY=" + .key'
```

If the inference client needs System One, use
`"allowed_routes":["/v1/decisions","/v1/systemone"]`.

Only if a separate read-only consumer exists:

```sh
admin_post /key/generate '{"key_alias":"codesearch-ro","user_id":"<codesearch-ro-user-id>","models":["go-qwen3-embedding-8b"],"allowed_routes":["/v1/embeddings","/milvus"],"allowed_vector_store_indexes":[{"index_name":"codesearch_chunks_ro","index_permissions":["read"]}],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -r '"CODESEARCH_RO_KEY=" + .key'
```

Only when the approver service exists:

```sh
admin_post /user/new '{"user_id":"<approver-user-id>","user_role":"proxy_admin","auto_create_key":false}'
admin_post /key/generate '{"key_alias":"skill-approver","user_id":"<approver-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/skill-hub/submissions"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -r '"SKILL_APPROVER_ADMIN_KEY=" + .key'
```

Then `unset ADMIN_KEY`.

The top-level `allowed_vector_store_indexes` field is stored in key metadata, next
to the fields sent in `metadata`; the permission check reads it there. `[source]`

If a key is wrong or exposed, block or delete it (`/key/block`, `/key/delete`)
and issue a new one.

### Steps 8 and 9

Run sections 5.8 and 5.9. Enable Autolearn and Codesearch against production only
after every check passes and the residual limit under "Spend logs" is accepted.

Client obligations: filter secrets and personal data before sending memory,
skills or embeddings; the embedding models are listed without zero data
retention `[unverified]`. Codesearch never sends `dbName` or partition fields,
sets `deleted` on every entity, filters `deleted == false` on every search and
query, checks `deleted` on `get` results, and never hard-deletes. Milvus reports
many errors as HTTP 200 with a non-zero `code`. `[PR #1350]` `[PR #1349]`

## 4. Doco-CD and Infisical permissions

By repository configuration there is **one** Doco-CD machine identity: one
`SECRET_PROVIDER_CLIENT_ID` / `SECRET_PROVIDER_CLIENT_SECRET` pair in
`/doco-cd`, used to deploy both controllers (`.doco-cd.main-devnode.yaml` and
`.doco-cd.updater-devnode.yaml`). `[repo]` The identities and grants that really
exist can only be checked in Infisical.

**Read only**, environment `prod`:

|Path|Needed by stack|
|---|---|
|`/traefik`|`traefik` (missing from the root README's folder list)|
|`/doco-cd`|controller stacks (both targets)|
|`/searxng`|`searxng`|
|`/crawl4ai`|`crawl4ai`, `morphic`|
|`/litellm`|`litellm` (without `/litellm/agents`, section 2.3)|
|`/milvus`|`milvus`, `litellm` (RW/RO passwords) `[PR #1350]`|
|`/morphic`|`morphic`|

- Doco-CD gets no create, update or delete rights.
- Provisioning uses a separate temporary identity with list and create rights,
  revoked after use. `[repo]`
- No Autolearn, Codesearch or approver workload gets read access to `/litellm`
  itself or to `/milvus`; each reads only its own path from section 2.3.

### Qdrant teardown (two stages) `[PR #1347]` `[PR #1352]`

1. **Merge #1347** (after #1350, rebased). It keeps the `litellm-vector` stack
   entry with `destroy` enabled, so on the next deployment Doco-CD **destroys that
   stack's containers, volumes and images**. This is operator-approved for this
   stack only; it holds no data.
2. Confirm the teardown and check the Doco-CD logs for the destroy stage:

   |Command|Expected|
   |---|---|
   |`docker ps -a --filter name=qdrant`|no container|
   |`docker volume ls`|no `litellm-vector_qdrant-data`|
   |`docker images qdrant/qdrant`|no image|

3. **Only then merge #1352** (retarget it to `main` if that did not happen
   automatically). It removes the stack entry and `apps/litellm/memory/`.
4. Only then clean up Infisical, coordinated with the owner of the Qdrant pull
   requests. Do it earlier and stage 1 cannot read its secret.

The repository names **two** Qdrant paths; check both:

|Path|Named in|Action after stage 2|
|---|---|---|
|`/litellm/qdrant/QDRANT_API_KEY`|`.doco-cd.main-devnode.yaml` (what Doco-CD reads)|delete the secret and folder|
|`/qdrant/QDRANT_API_KEY`|root README, `apps/litellm/README.md`, memory README, `bootstrap-infisical.py` on `main`|delete if present; revoke Doco-CD read access to `/qdrant`|

If Doco-CD has a separate grant on `/litellm/qdrant`, revoke it as well.

## 5. Checks per step

### 5.1 Already verified (offline, not on a live system)

|What|How|
|---|---|
|#1347: 11 tests pass|Reported in the PR; not re-run for this runbook|
|#1348: 27 tests pass; guard behaviour against a local proxy and mock upstream|Reported in the PR; not re-run|
|#1350: 29 offline tests pass, including `docker compose config`|Reported in the PR; not re-run|
|Merge conflicts in section 3|`git merge-tree`, run for this runbook|
|Key fields, admin-only grants, `/milvus` read and write operations, `/v1/indexes` admin-only, route restriction applies to admins, submission revision handling, key-level `store_prompts_in_spend_logs`, spend-log columns|Read in the 1.111.0 package source|

Offline tests to re-run after conflict resolution:

```sh
python3 -m unittest discover -s apps/litellm/tests
bash -n scripts/generate-secrets.sh
bash -n apps/litellm/vector/admin.sh   # exists with #1350
python3 -m py_compile scripts/bootstrap-infisical.py
```

Expected: all tests `OK`, no output from the other commands.

### Verifiable only live (5.2 to 5.9)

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

The read-only user's calls and expected responses are in the go-live gate in
`apps/litellm/vector/README.md` `[PR #1350]` (`HTTP 200`, `"code":0` for reads;
`HTTP 403` `PermissionDenied` for insert, upsert, delete and drop).

Additionally check the writer and the remaining rows of the table in step 5. Run
in the same shell, after the gate's read-only checks and before its revoke and
drop. These request shapes are `[unverified]`.

```sh
read -rsp 'RW password: ' RW_PASSWORD; echo
milvus_rw() { # path json
  printf 'header = "Authorization: Bearer litellm_codesearch_rw:%s"\n' "$RW_PASSWORD" |
    docker exec -i milvus curl -sS --config - -H 'Content-Type: application/json' \
      -w '\nHTTP %{http_code}\n' -d "$2" "http://localhost:19530/v2/vectordb/$1"
}
milvus root collections/create '{"collectionName":"rbac_check_ungranted","dimension":4}'
# must succeed
milvus_rw entities/query  '{"collectionName":"rbac_check","filter":"id == 1","outputFields":["id"]}'
milvus_rw entities/insert '{"collectionName":"rbac_check","data":[{"id":2,"vector":[0.1,0.2,0.3,0.4],"deleted":false}]}'
milvus_rw entities/upsert '{"collectionName":"rbac_check","data":[{"id":2,"vector":[0.1,0.2,0.3,0.4],"deleted":false}]}'
# must be rejected
milvus_rw entities/delete    '{"collectionName":"rbac_check","filter":"id == 2"}'
milvus_rw collections/drop   '{"collectionName":"rbac_check"}'
milvus_rw collections/create '{"collectionName":"rbac_check_forbidden","dimension":4}'
milvus_rw entities/query     '{"collectionName":"rbac_check_ungranted","filter":"id >= 0","limit":1}'
milvus    ro collections/create '{"collectionName":"rbac_check_forbidden","dimension":4}'
milvus    ro entities/query     '{"collectionName":"rbac_check_ungranted","filter":"id >= 0","limit":1}'
# cleanup
milvus root collections/drop '{"collectionName":"rbac_check_ungranted"}'
unset RW_PASSWORD; unset -f milvus_rw
```

A rejection counts only if the message names a permission problem; a schema or
syntax error proves nothing.

### 5.6 Index registration

`GET https://<proxy-host>/v1/indexes` with the master key lists
`codesearch_chunks` on `milvus-codesearch-rw` pointing to `codesearch_chunks_v1`.
`codesearch_chunks_ro` (on `milvus-codesearch-ro`) appears only if a read-only
consumer was set up.

### 5.7 Keys

`GET https://<proxy-host>/key/info?key=<key-hash>` with the master key (use the
hash, not the key, so that the key does not appear in URLs or logs). Expected:
`user_id`, `models`, `allowed_routes` as in section 1,
`metadata.store_prompts_in_spend_logs` is `false`, and for Codesearch
`metadata.allowed_vector_store_indexes` as in section 1.

### 5.8 Smoke tests

Auxiliary aliases (uses a temporary key holding the three auxiliary aliases, the
routes `/v1/embeddings` and `/v1/decisions` and the spend-log metadata, see
#1348's README; delete it afterwards):

```sh
python3 apps/litellm/tests/smoke_go_auxiliary.py https://<proxy-host>
# With #1348:
python3 apps/litellm/tests/smoke_go_auxiliary.py https://<proxy-host> --negative --guard-key --dimensions go-qwen3-embedding-8b=4096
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
|Autolearn inference|`POST /v1/decisions` with `go-jev-1.14`; `/v1/systemone` only if listed|succeed|
|Autolearn inference|`POST /v1/embeddings`; `POST /v1/chat/completions`; `GET /v1/memory`; `GET /v1/models` unless approved|rejected|
|Codesearch RW|`upsert`; `search` with `"annsField":"embedding"` on `codesearch_chunks`|succeed|
|Codesearch RW|`POST /milvus/v2/vectordb/entities/delete`|rejected|
|RO consumer, if any|search on `codesearch_chunks_ro`|succeeds|
|RO consumer, if any|upsert on `codesearch_chunks_ro`; any call using `codesearch_chunks`|rejected (403)|
|approver|list the test submission; approve with a stale `expected_revision` after the submitter edited it|list succeeds; `409`, nothing published|
|approver|approve with the current revision|succeeds; reject instead if it must not be published|
|approver|`GET /key/list`; `POST /v1/embeddings`|rejected|

`/milvus` calls go to `https://<proxy-host>/milvus/v2/vectordb/entities/<op>`
with the alias as `collectionName`. Never send `dbName`.

Also confirm:

- Searches with `"filter": "deleted == false"` hide a soft-deleted entity.
- Data and Milvus users persist across a stack restart.
- Volumes `etcd`, `minio` and `milvus` are backed up and restored as one set.
- `admin.sh purge <collection>` (irreversible) removes soft-deleted entities;
  test it on a throwaway collection.
- Without a key, `/public/skill_hub` is empty (with #1348).

### 5.9 Spend logs

Send synthetic requests whose text contains a unique random `<canary>` (letters
and digits only): an embedding, a decision, a memory write, a Codesearch `upsert`
through `/milvus`, and one request that fails with an error. Send them with the
issued keys, and one embedding with a temporary key **without** the spend-log
metadata, which tests the global setting. Spend logs are written in batches; wait
a few minutes.

```sh
docker exec litellm printenv STORE_PROMPTS_IN_SPEND_LOGS

docker exec -i litellm-postgres psql -U litellm -d litellm <<'SQL'
SELECT call_type, metadata->>'user_api_key_alias' AS key_alias,
       count(*) AS rows,
       count(*) FILTER (WHERE strpos(to_jsonb(s)::text, '<canary>') > 0) AS rows_with_canary,
       max(length(messages::text)) AS messages_len,
       max(length(response::text)) AS response_len,
       max(length(proxy_server_request::text)) AS request_len,
       count(*) FILTER (WHERE coalesce(metadata->>'user_api_key_user_email', '') <> '') AS rows_with_email,
       count(*) FILTER (WHERE coalesce(requester_ip_address, '') <> '') AS rows_with_ip
FROM "LiteLLM_SpendLogs" s
WHERE "startTime" > (now() AT TIME ZONE 'utc') - interval '1 hour'
GROUP BY 1, 2
ORDER BY 1, 2;
SQL
```

|Check|Expected|
|---|---|
|`printenv`|no output|
|Rows|one or more for every request sent, including the temporary key; no rows means the check proves nothing|
|`rows_with_canary`|`0` everywhere: no prompt or embedding text|
|`messages_len`, `response_len`, `request_len`|empty object only (a few characters)|
|`rows_with_email`|greater than `0` where the key owner has an e-mail (residual limit)|
|`rows_with_ip`|greater than `0` unless IP logging was disabled (residual limit)|

A canary hit blocks going live. The query and the expected values are
`[unverified]`. It prints counts only; do not copy e-mail or IP values into
reports.

Finally remove all test memories, test skills, probe data and temporary keys.

## 6. Open questions

|ID|Question|Blocks|
|---|---|---|
|Q2a|The rule says each following branch is rebased by its own work session, but conflicts are resolved by the session owning the **just-merged** pull request. Conflicts appear while rebasing the following branch. Which session edits that branch?|step 3|
|Q4a|Where does the allowlist of managed skills live and what is on it? Which hash is used and where are duplicate records kept? Who builds and runs the approver?|approver|
|Q5a|Accept the paths in section 2.3? Does Infisical allow excluding subfolders from the Doco-CD grant on `/litellm`?|step 7|
|Q6a|Who approves `GET /v1/models` or `/model/info` for the capability check?|only if needed|
|Q7a|Remaining collection schema (is `chunk_uid` the primary key, `model_fp` type, namespace filter fields, `VARCHAR` lengths), index type and metric type?|step 6|
|Q8|Which pull request sets the global `store_prompts_in_spend_logs: false`? None listed does. Are rows already stored with content to be purged? Are the e-mail and IP reductions wanted?|step 7|
|Q11|"Unchanged since submission" and "`expected_revision` of the checked revision" differ for a submission edited before the check. Are edited submissions (`revision` > 0) eligible? Until answered: no.|approver|
