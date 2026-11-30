# LiteLLM agent infrastructure: provisioning runbook

Operator runbook for the LiteLLM 1.111.0 proxy behind Doco-CD and the identities
used by Autolearn, review/decision callers and the skill auto-approver.

**Historical provisioning runbook:** the ZDR-oriented instructions below describe the earlier configuration and restricted auxiliary keys. Current global diagnostic settings enable prompt storage and message logging; see [LiteLLM README](../../apps/litellm/README.md#temporary-message-logging). Keep explicit false on auxiliary keys unless deliberately changed. Do not execute the old global-off instructions as current deployment policy.

**Nothing in this runbook has been run against a live system.** All values are
placeholders. Never commit real values.

## 0. Basis and status

Written against `main` @ `9333609` and this unmerged pull request:

|Source|State when written|Provides|
|---|---|---|
|#1348 @ `e78c3db`|draft|Auxiliary alias guard, restricted-key recipe, marketplace auth, prompt storage off|

The contracts document is on `main` as
`docs/litellm/agent-api-contracts.md` (#1349); #1351 added this runbook.

The Qdrant teardown is already merged: #1347, #1352 and #1353 are on `main`.
`apps/litellm/memory/`, the `litellm-vector` stack entry and its teardown notes
are gone. Only the Infisical cleanup and the host residue check remain
(section 4).

Re-check this runbook if #1348 changes before it is merged.

Evidence labels used below:

|Label|Meaning|
|---|---|
|`[repo]`|Read in this repository (`main`).|
|`[PR #n]`|Read in that unmerged pull request.|
|`[source]`|Read in the LiteLLM 1.111.0 Python package. Not run, not compared with the container image.|
|`[unverified]`|Assumption or vendor behaviour. Confirm live.|
|`[proposed]`|Recommendation or naming made by this runbook. Not implemented anywhere.|

`[unverified]` also covers vendor behaviour (Infisical, Doco-CD); there is no
separate `[vendor]` label.

Placeholders: `PROXY_HOST` (an environment variable you set), `<...-user-id>`,
`<key-hash>`, `<canary>`.

**Run every command block in `bash` on the operator host or the Docker host**, not
in `sh`: the blocks use `read -rsp`, process substitution and shell functions.

Open questions are listed in section 6. Resolve them before the step they block.

## 1. Identities and rights

**No identity below ever receives `LITELLM_MASTER_KEY`.** The master key and
`LITELLM_SALT_KEY` stay with the operator and the services that need them. Never
give an agent a proxy-admin key.

|Identity|LiteLLM user|`models`|`allowed_routes`|
|---|---|---|---|
|Autolearn storage (and Skills Hub submitter)|`<autolearn-user-id>`, role `internal_user`|`["go-text-embedding-3-small"]`, only so that the list is not empty|`["/v1/memory", "/skill-hub"]`|
|Autolearn inference (also covers review and decisions)|`<autolearn-inference-user-id>` `[proposed]`|`["go-jev-1.14"]`|`["/v1/decisions", "/v1/models", "/model/info"]`, optionally plus `"/v1/systemone"`|
|Skill auto-approver (own service)|`<approver-user-id>`, role `proxy_admin`|one alias|`["/skill-hub/submissions"]` `[proposed]`|

Rules:

- `models` is never empty: an empty list allows **all** models. `[source]`
- `allowed_routes` is never omitted for an agent key. Entries match by prefix,
  and a trailing `*` is a real wildcard for **every** role: `/v1/*` grants every
  `/v1` route, not a literal prefix. Never use a wildcard; list each route
  explicitly. `[source]`
- Only a proxy admin can set `allowed_routes`, apart from the `llm_api_routes` /
  `info_routes` presets that `key_type` selects. Key generation itself is
  admin-only, so this is not a bypass; the preset path is not live-tested here
  `[unverified]`. `[source]`
- Every key issued from this runbook carries
  `"metadata": {"store_prompts_in_spend_logs": false}` (see "Spend logs").

**No vector-store backend is configured.** The backend choice is open; this
runbook issues no Codesearch or other vector identity, and grants no index
permission or alias. Native `/v1/memory` remains the Autolearn storage API.

### Autolearn

- The storage identity is a **dedicated submitter identity**, never a shared team
  key: no other key carries `<autolearn-user-id>`, and it has no `team_id`. The
  approval rule below depends on this.
- The inference key has no embeddings and no chat completions. The agent calls the
  **alias** `go-jev-1.14`, not an upstream model name.
- `/v1/models` and `/model/info` are approved for this key, for reading (the
  capability check).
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
2. The skill is on the allowlist of managed skills.
3. The content is unchanged since it was checked. Approval is sent with
   `expected_revision` set to the checked revision; an update in between answers
   `409` and nothing is approved.
4. It was never rejected.
5. The submission is Markdown only (inspect the archive, not just the proposal).
6. The hash and duplicate check passes.
7. No hard exclusion applies: binaries, policy files, `AGENTS.md`, or
   instructions to circumvent rules.

An edited submission (`revision` > 0) is not excluded for that reason alone.
**Every other combination goes to a human.** The approver uses its own admin key.
#1349 still says a human admin approves; this rule is the narrow exception and
#1349 should be updated to match.

**Ownership:** the allowlist, hashes, duplicate and rejection records belong to
the Autolearn auto-approver service, as does its operation. None of that lives in
this repository, which only provides the secret path and the key.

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
  key and publishes its own Hub writes without review. `[source]` Never issue it
  unrestricted.
- Always send `expected_revision`. If omitted it counts as `0`. `[source]`
- Treat submission content as untrusted input; do not let it steer the approval
  logic. `[proposed]`

### Spend logs

Two measures, both required:

|Measure|Where|State|
|---|---|---|
|`general_settings.store_prompts_in_spend_logs: false`|proxy config, global|in #1348; `main` still sets `true`|
|`"metadata": {"store_prompts_in_spend_logs": false}`|every issued key (defense in depth)|step 2|

#1348's guard also removes the client header
`litellm-disable-message-redaction`. `[PR #1348]`

- The key setting wins over the global setting, including a global `true`.
  `[source]`
- The global setting alone can be overridden: the environment variable
  `STORE_PROMPTS_IN_SPEND_LOGS=true` re-enables storage, and settings stored in
  the database or set in the admin UI can differ from `config.yaml`. `[source]`
- `/key/update` calls that send `metadata` must include the field again.
  `[unverified]`
- Neither measure removes rows already written while storage was on. **They are
  not deleted automatically.** Cleaning them up is a separate action that the user
  has to decide on; this runbook does not perform it.

**Residual limit: spend logs are not anonymous and not content-free by
guarantee.** With prompt storage off, `LiteLLM_SpendLogs` still holds metadata,
including the **key owner's e-mail** (`metadata.user_api_key_user_email`) and the
**requester IP** (`requester_ip_address`), plus key hash and alias, user and team
IDs, user agent, model, token counts, spend and timestamps. `[source]`
Client-supplied identifiers such as end user, request tags, `spend_logs_metadata`
and session ID are stored too, so clients must never put content into them. Error
messages and tracebacks are redacted by pattern only and may still echo input.
`[source]` Other log destinations (container logs, callbacks) are not covered.

**Decision:** e-mail and requester IP are kept for now and accepted as a
documented residual limit.

## 2. Secret inventory

Entry format everywhere: `VARIABLE_NAME=value`, one per line. No quotes, no
spaces around `=`. Infisical: project and environment as referenced in
`.doco-cd.main-devnode.yaml`, environment `prod`.

Generators print **new** values on every run. Never use them to replace existing
values, above all `LITELLM_SALT_KEY` and `POSTGRES_PASSWORD`.

### 2.1 `/litellm` `[repo]`

|Variable|Source|
|---|---|
|`LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY`, `POSTGRES_PASSWORD`|`generate-secrets.sh litellm`, or bootstrap with `--fresh`. **Existing installation: reuse, do not generate.**|
|`UI_PASSWORD`|Bootstrap with `--fresh` only (the shell generator does not print it); otherwise enter manually|
|`OPENCODE_GO_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`|Manual, issued by the provider|
|`GENERIC_CLIENT_ID`, `GENERIC_CLIENT_SECRET`|Manual, from the OIDC provider|
|`GENERIC_AUTHORIZATION_ENDPOINT`, `GENERIC_TOKEN_ENDPOINT`, `GENERIC_USERINFO_ENDPOINT`, `PROXY_BASE_URL`, `SEARXNG_API_BASE`, `UI_USERNAME`|Non-secret defaults created by the bootstrap|

Manual values: `bash scripts/generate-secrets.sh --infisical litellm --apply --prompt`.

### 2.2 Virtual keys (manual, `/key/generate`)

No script generates these. They are created through the LiteLLM admin API in
step 2 of section 3. The path convention is `/litellm/agents/<consumer>`;
variable names and the consumer folder names are `[proposed]`.

|Infisical path (`prod`)|Variables|Read access|
|---|---|---|
|`/litellm/agents/autolearn`|`AUTOLEARN_STORAGE_KEY`, `AUTOLEARN_INFERENCE_KEY`|Autolearn machine identity only|
|`/litellm/agents/skill-approver`|`SKILL_APPROVER_ADMIN_KEY`|Approver service identity only|

- One machine identity per consumer, **read only**, on exactly its own path.
- **Doco-CD gets no read access to `/litellm/agents`.** These keys are not needed
  as container environment variables.
- The user creates the folders and secrets manually.
  (`scripts/bootstrap-infisical.py` creates top-level folders only. `[repo]`)
- **Gate before storing any key:** confirm in Infisical that no Doco-CD grant,
  including the one on `/litellm`, reaches `/litellm/agents` or its subfolders.
  If it cannot be excluded, stop and store no key. `[unverified]`

### 2.3 Removed with Qdrant `[repo]`

`QDRANT_API_KEY`, its generator case and its bootstrap entry, together with
`apps/litellm/memory/` and the `litellm-vector` stack entry. All of this is
already on `main` (#1347, #1352, #1353); only the Infisical values and the host
residue check remain (section 4).

## 3. Sequence and gates

Merge order: **#1348 first**. The Qdrant teardown (#1347, #1352, #1353) is
already merged. Do not start a step before the previous gate passes. Merging to
`main` deploys automatically.

|Step|Action|Gate to continue|
|---|---|---|
|1|Test #1348 on staging, merge it|Deployed and healthy; prompt storage off; count of old content rows reported|
|2|Spend logs off, issue keys|Key properties match section 1|
|3|Smoke tests and spend-log check|All pass|
|4|Enable Autolearn live||

The Qdrant teardown is already on `main`; only its Infisical cleanup and the host
residue check remain (section 4).

### Step 1: #1348

On `main` the guard does not restrict which endpoint an auxiliary alias serves and
does not strip caller-supplied upstream fields. `[repo]` `[PR #1348]` #1348 is not
live-tested: test it on a staging proxy before merging. Issue no auxiliary-alias
key before it is deployed. #1348 also switches global prompt storage in spend
logs off.

### After deploying #1348: count stored content (read only)

Rows written while prompt storage was on keep their content. After #1348 is
deployed, count them and **report the number to the user**. **Delete or change
nothing without the user's explicit word.** There is no automatic cleanup.

The query below is a **placeholder template: check it against the live schema and
the stored values before running it** (column names were read from the 1.111.0
Prisma schema `[source]`; how an empty value is stored is `[unverified]`). Open a
shell with `docker exec -it litellm-postgres psql -U litellm -d litellm`.

```sql
-- TEMPLATE, verify before running. Counts only; never select the contents.
SELECT count(*)
FROM "LiteLLM_SpendLogs"
WHERE coalesce(messages::text, '')             NOT IN ('', 'null', '{}', '[]', '"{}"')
   OR coalesce(response::text, '')             NOT IN ('', 'null', '{}', '[]', '"{}"')
   OR coalesce(proxy_server_request::text, '') NOT IN ('', 'null', '{}', '[]', '"{}"');
```

The count covers the three columns only; error details in `metadata` are not
included.

### Step 2: spend logs and keys

Confirm that #1348's `store_prompts_in_spend_logs: false` is deployed. Complete
the subfolder gate in section 2.2.

Create users. **Always send `"auto_create_key": false`**: the default creates an
additional key on `/user/new`. `[source]`

Keep this whole step in **one bash shell**; the helper, `PROXY_HOST` and
`ADMIN_KEY` are set here and reused below. `curl` fails on a 4xx/5xx and `jq -e`
prints nothing, so a failed call cannot store an empty key.

```bash
export PROXY_HOST='<proxy-host>'
set -euo pipefail
read -rsp "LiteLLM master key: " ADMIN_KEY; echo
admin_post() {
  curl -sS --fail-with-body "https://$PROXY_HOST$1" \
    -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
    -H 'Content-Type: application/json' -d "$2"
}

admin_post /user/new '{"user_id":"<autolearn-user-id>","user_role":"internal_user","auto_create_key":false}'
```

Repeat `/user/new` for the other `<...-user-id>` values in section 1.

Each command below prints one `VARIABLE_NAME=value` line. Store it directly in its
path from section 2.2; do not redirect it into a file in the repository.

```bash
admin_post /key/generate '{"key_alias":"autolearn-storage","user_id":"<autolearn-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/v1/memory","/skill-hub"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -er 'select(.key and (.key | startswith("sk-"))) | "AUTOLEARN_STORAGE_KEY=" + .key'

admin_post /key/generate '{"key_alias":"autolearn-inference","user_id":"<autolearn-inference-user-id>","models":["go-jev-1.14"],"allowed_routes":["/v1/decisions","/v1/models","/model/info"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -er 'select(.key and (.key | startswith("sk-"))) | "AUTOLEARN_INFERENCE_KEY=" + .key'
```

If the inference client needs System One, use
`"allowed_routes":["/v1/decisions","/v1/systemone","/v1/models","/model/info"]`.

Only when the approver service exists:

```bash
admin_post /user/new '{"user_id":"<approver-user-id>","user_role":"proxy_admin","auto_create_key":false}'
admin_post /key/generate '{"key_alias":"skill-approver","user_id":"<approver-user-id>","models":["go-text-embedding-3-small"],"allowed_routes":["/skill-hub/submissions"],"metadata":{"store_prompts_in_spend_logs":false}}' | jq -er 'select(.key and (.key | startswith("sk-"))) | "SKILL_APPROVER_ADMIN_KEY=" + .key'
```

Then `unset ADMIN_KEY`.

If a key is wrong or exposed, block or delete it (`/key/block`, `/key/delete`)
and issue a new one.

### Steps 3 and 4

Run sections 5.4 and 5.5. Enable Autolearn against production only after every
check passes and the residual limit under "Spend logs" is accepted.

Client obligations: filter secrets and personal data before sending memory,
skills or embeddings; the embedding models are listed without zero data retention
`[unverified]`. `[PR #1349]`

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
|`/litellm`|`litellm`. **Not `/litellm/agents`** (section 2.2)|
|`/morphic`|`morphic`|

- Doco-CD gets no create, update or delete rights.
- Provisioning uses a separate temporary identity with list and create rights,
  revoked after use. `[repo]`
- No Autolearn or approver workload gets read access to `/litellm` itself; each
  reads only its own path from section 2.2.

### Qdrant cleanup (teardown already merged) `[repo]`

#1347, #1352 and #1353 are merged on `main` @ `b77417c`: the `litellm-vector`
stack entry, its `destroy` block, the Qdrant generator/bootstrap entries,
`apps/litellm/memory/` and the teardown notes are gone. Nothing of the teardown
remains to merge or to arm.

The remaining operator work is the Infisical cleanup and the host residue check,
coordinated with the owner of the Qdrant pull requests:

|Path|Named in before the teardown|Action|
|---|---|---|
|`/litellm/qdrant/QDRANT_API_KEY`|`.doco-cd.main-devnode.yaml` (what Doco-CD read)|delete the secret and folder|
|`/qdrant/QDRANT_API_KEY`|root README, `apps/litellm/README.md`, `bootstrap-infisical.py`|delete if present|

Revoke Doco-CD's read access to `/qdrant` and, if a separate grant on
`/litellm/qdrant` exists, to that path as well. Then confirm on the host that no
`qdrant` container, `litellm-vector_qdrant-data` volume or `qdrant/qdrant` image
is left:

|Command|Expected|
|---|---|
|`docker ps -a --filter name=qdrant`|no container|
|`docker volume ls`|no `litellm-vector_qdrant-data`|
|`docker images qdrant/qdrant`|no image|

Doco-CD only considers running containers `[unverified]`, so a stopped Qdrant
container may have survived the destroy stage. If anything is left, remove it by
hand. **This deletes the Qdrant volume and image permanently; the vector data is
not recoverable.** Only the `litellm-vector` stack is affected:

```bash
docker ps -a --filter name=qdrant          # confirm the container name first
docker rm -f litellm-vector-qdrant-1
docker volume rm litellm-vector_qdrant-data
docker rmi qdrant/qdrant:v1.20.2
```

Then delete the secrets above.

## 5. Checks per step

### 5.1 Already verified (offline, not on a live system)

|What|How|
|---|---|
|#1347 (merged): 11 tests pass|Reported in the PR; not re-run for this runbook|
|#1348: 28 tests pass; guard behaviour against a local proxy and mock upstream|Reported in the PR; not re-run|
|Key fields, admin-only grants, route restriction applies to admins, submission revision handling, key-level `store_prompts_in_spend_logs`, spend-log columns|Read in the 1.111.0 package source|

Offline tests to re-run:

```bash
python3 -m unittest discover -s apps/litellm/tests
bash -n scripts/generate-secrets.sh
python3 -m py_compile scripts/bootstrap-infisical.py
```

Expected: all tests `OK`, no output from the other commands.

### Verifiable only live (5.2 to 5.5)

None of the following has been run.

### 5.2 Deployment

|Command|Expected|
|---|---|
|`docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' litellm`|`running`, restarted after the merge|
|`curl -sS "https://$PROXY_HOST/health/liveliness"`|HTTP 200|

### 5.3 Keys

`GET https://<proxy-host>/key/info?key=<key-hash>` with the master key (use the
hash, not the key, so that the key does not appear in URLs or logs). Expected:
`user_id`, `models` and `allowed_routes` as in section 1, and
`metadata.store_prompts_in_spend_logs` is `false`.

### 5.4 Smoke tests

Auxiliary aliases (uses a temporary key holding the three auxiliary aliases, the
routes `/v1/embeddings` and `/v1/decisions` and the spend-log metadata, see
#1348's README; delete it afterwards):

```bash
python3 apps/litellm/tests/smoke_go_auxiliary.py "https://$PROXY_HOST"
# With #1348:
python3 apps/litellm/tests/smoke_go_auxiliary.py "https://$PROXY_HOST" --negative --guard-key --dimensions go-qwen3-embedding-8b=4096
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
|Autolearn inference|`GET /v1/models`; `GET /model/info`|succeed|
|Autolearn inference|`POST /v1/embeddings`; `POST /v1/chat/completions`; `GET /v1/memory`|rejected|
|approver|list the test submission; approve with a stale `expected_revision` after the submitter edited it|list succeeds; `409`, nothing published|
|approver|approve with the current revision|succeeds; reject instead if it must not be published|
|approver|`GET /key/list`; `POST /v1/embeddings`|rejected|

Also confirm: without a key, `/public/skill_hub` is empty (with #1348).

### 5.5 Spend logs

Send synthetic requests whose text contains a unique random `<canary>` (letters
and digits only): an embedding, a decision, a memory write, and one request that
fails with an error. Send them with the issued keys, and one embedding with a
temporary key **without** the spend-log metadata, which tests the global setting.
Spend logs are written in batches; wait a few minutes.

```bash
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
|`rows_with_ip`|greater than `0` (residual limit)|

Send the canary only after #1348 is deployed; older rows are not checked or
changed here. A canary hit blocks going live. The query and the expected values are
`[unverified]`. It prints counts only; do not copy e-mail or IP values into
reports.

Finally remove all test memories, test skills, probe data and temporary keys.

## 6. Open questions

None blocking.

Pending user decision, not blocking: whether to clean up spend-log rows already
stored with content (count them first, section 3).
