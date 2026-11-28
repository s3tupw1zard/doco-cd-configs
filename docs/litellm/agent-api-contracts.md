# LiteLLM agent API contracts (LiteLLM 1.111.0)

Contract for follow-up projects (codesearch, autolearn) that call this
repository's LiteLLM proxy. State of `main` at commit `9159601`.

**Nothing in this document has been live-tested.** No request was sent to a
deployed proxy, a database, Milvus or a model provider.

## Evidence labels

| Label | Meaning |
|---|---|
| `[source-verified 1.111.0]` | Read in the LiteLLM 1.111.0 Python package source. Not run, and not compared with the pinned container image. |
| `[live-tested]` | Observed on a running deployment. **No statement carries this label yet.** |
| `[repo config]` | Read from files in this repository on `main`. |
| `[PR #1348, unmerged]` | Behaviour proposed in an open pull request. Do not rely on it until merged and deployed. |
| `[vendor, unverified]` | Provider or catalogue claim, not checked here. |
| `[decision]` | Project decision, not a property of the software. |
| `[PENDING]` | Not defined yet. |

Source paths such as `proxy/memory/memory_endpoints.py:291` are relative to the
`litellm/` package directory of version 1.111.0.

All examples are synthetic. `<proxy-host>` and `$LITELLM_AGENT_KEY` are
placeholders.

## 1. Authentication

- Send `Authorization: Bearer $LITELLM_AGENT_KEY`.
  `[source-verified 1.111.0]`
- **Never give an agent the master key or any proxy-admin key.** Agents get a
  restricted virtual key. Admin steps (key creation, skill approval, vector
  index registration) are done by a person or a trusted server-side process.
  `[decision]`
- The master key is configured as `general_settings.master_key` from
  `LITELLM_MASTER_KEY`. `[repo config]`

| Key property | Effect |
|---|---|
| `models` | Restricts model aliases. An empty list (with no access groups) means **all** models. `[source-verified 1.111.0]` (`proxy/auth/auth_checks.py:5049`) |
| `allowed_routes` | A non-empty list restricts the key to matching routes. Entries match by prefix (`/v1/memory` also covers `/v1/memory/{key}`) or wildcard (`/v1/*`). Python wrapper checked, Rust implementation (`auth_route_matches_prefix`, `rust_bridge/_native.pyi:530`) not checked. An empty list does not restrict LLM API routes, and it grants nothing extra: for a non-admin, routes that are neither LLM API nor self-managed (nor allowed by an info or role rule) stay admin-only (`proxy/auth/route_checks.py:421-436`). `[source-verified 1.111.0]` (`proxy/auth/route_checks.py:152`) |
| Setting `allowed_routes` | Only `PROXY_ADMIN` can set it explicitly. Non-admins can request only preset route buckets through `key_type`. A key can also receive it from `litellm_settings.default_key_generate_params.allowed_routes` (`key_management_endpoints.py:1067-1087`); this repository does not set that `[repo config]`. `[source-verified 1.111.0]` (`proxy/management_endpoints/key_management_endpoints.py:1139`) |
| `llm_api_routes` | A broad group. It includes chat, `/v1/skills` and the `/milvus` passthrough. Do not use it for a narrow agent key; list routes instead. It does not include `/v1/memory`. `[source-verified 1.111.0]` (`proxy/_types.py`, `LiteLLMRoutes`) |
| `user_id` / `team_id` | Determine ownership and visibility of memory entries and skills. `[source-verified 1.111.0]` |

A restricted key lists only the routes and models it needs. `[decision]`

## 2. Embeddings

`POST /v1/embeddings` `[source-verified 1.111.0]`

| Alias | Upstream model `[repo config]` | `max_input_tokens` `[repo config]` | Vector dimensions `[vendor, unverified]` |
|---|---|---|---|
| `go-qwen3-embedding-8b` | `openai/qwen3-embedding-8b` | 32768 | 4096 |
| `go-text-embedding-3-small` | `openai/text-embedding-3-small` | 8192 | 1536 |

- `max_input_tokens` is declared metadata. Whether the proxy enforces it was not
  verified; chunk on the client side.
- Measure the dimension from a real response before creating a collection. Use
  one model and one dimension per collection; changing the model requires
  re-embedding. `[decision]`

Request body: OpenAI format with `model`, `input`, and optionally
`encoding_format` and `dimensions`.

```json
{
  "model": "go-text-embedding-3-small",
  "input": ["synthetic example text"],
  "encoding_format": "float"
}
```

The vector is at `data[i].embedding` (OpenAI response format).

### `dimensions`

LiteLLM treats the two aliases differently
`[source-verified 1.111.0]` (`utils.py:4940-4958`):

- A model name containing `text-embedding-3` passes `dimensions` through.
- Any other `openai/` model, including `qwen3-embedding-8b`, rejects it unless
  the deployment lists `allowed_openai_params: [dimensions]`. The error is
  `UnsupportedParamsError` with `status_code` **500**, and its message is
  misleading: it talks about `text-embedding-3` (`utils.py:4955-4958`).
- `drop_params: true` drops the parameter silently instead, whether set globally
  or **as a field in the request** (`utils.py:4951`). This repository sets the
  global `drop_params: false` `[repo config]`; do not send the request field.

On `main` the Qwen alias has **no** `allowed_openai_params`, so do not send
`dimensions` to it `[repo config]`. Adding it is part of
`[PR #1348, unmerged]`. Whether either upstream honours `dimensions` is
`[vendor, unverified]`.

### Data retention

- Both embedding models are listed with `zdr:false` (no zero data retention).
  `[vendor, unverified]`
- **Filter secrets and personal data (PII) before sending anything to
  `/v1/embeddings`.** The client is responsible; neither the proxy
  configuration nor the guard does this. `[decision]` `[repo config]`

## 3. Decisions

Alias: `go-jev-1.14` (`mode: evaluation`). It is not a chat model.
`[repo config]`

### `POST /v1/decisions` (OpenAI Decisions format)

`[source-verified 1.111.0]` (`proxy/decisions_endpoints/endpoints.py:252`,
`types/decisions.py`)

```json
{
  "model": "go-jev-1.14",
  "input": "Synthetic example: the build passed.",
  "questions": [
    {"type": "predicate", "name": "passed", "instructions": "Did the build pass?"}
  ]
}
```

Response shape (values are invented):

```json
{
  "model": "go-jev-1.14",
  "answers": [{"type": "predicate", "name": "passed", "probability": 0.97}],
  "usage": {"input_tokens": 20, "output_tokens": 1, "total_tokens": 21}
}
```

- 1 to 128 questions. Answers come back **in question order**.
- A predicate question accepts only `type`, `name` (optional) and
  `instructions`.
- An answer can be `{"type": "refusal", "name": ...}` without a probability.
  Handle it.
- Other question types are `choice`, `score` and `box`. Provider support for
  them through this alias is not verified.
- Streaming is not supported.

### `POST /v1/systemone` (System One format)

`[source-verified 1.111.0]` (`proxy/decisions_endpoints/endpoints.py:208`)

```json
{
  "model": "go-jev-1.14",
  "state": "Synthetic example: the build passed.",
  "questions": {
    "passed": {"type": "noul", "instructions": "Did the build pass?"}
  }
}
```

`answers` is an object keyed by question name; a `noul` answer is
`{"type": "noul", "noul": <probability>}`.

### Guard behaviour

- On `main`, the guard exempts the three auxiliary aliases from the session
  header requirement and sets `extra_headers` to `{}`. It does **not** restrict
  which endpoint an alias is used on, and does not strip other caller fields.
  `[repo config]` (`apps/litellm/opencode_guard.py`)
- Rejecting other endpoints with 400 and removing caller-supplied `api_key`,
  `headers`, `extra_body` and `provider_specific_header` is
  `[PR #1348, unmerged]`. Clients must not send these fields.

## 4. Memory

Native PostgreSQL-backed CRUD. `[source-verified 1.111.0]`
(`proxy/memory/memory_endpoints.py`, `types/memory_management.py`,
`proxy/schema.prisma` `LiteLLM_MemoryTable`)

| Operation | Request | Notes |
|---|---|---|
| Create | `POST /v1/memory` with `key`, `value`, optional `metadata` | Duplicate key → **409** |
| List | `GET /v1/memory` | `key`, `key_prefix`, `search`, `page` (default 1), `page_size` (default 50, max 500). Returns `{"memories": [...], "total": n}`, newest `updated_at` first |
| Read | `GET /v1/memory/{key}` | Not visible or not existing → 404 |
| Upsert | `PUT /v1/memory/{key}` with `value` and/or `metadata` | Creating through PUT requires `value` |
| Delete | `DELETE /v1/memory/{key}` | Removes the row |

```json
{
  "key": "demo-project/convention/example",
  "value": "Synthetic example entry.",
  "metadata": {"source": "example"}
}
```

All of the following is `[source-verified 1.111.0]`:

- **Access:** a non-admin key gets 403 on `/v1/memory` unless an entry in its
  `allowed_routes` matches it. The refusal is the fallback at
  `proxy/auth/route_checks.py:421-436`. Wildcards such as `/v1/*` **also open
  memory** (`:430-432`), so do not grant them. Only an admin can set
  `allowed_routes`.
- `value` is a string. `metadata` is any JSON value; `"metadata": null` in a PUT
  clears it.
- `key` is **globally unique** across all users and teams. A 409 can therefore
  refer to a row the caller cannot see, which also reveals that the key exists.
  Namespace keys per project and owner.
- **No concurrency control:** no ETag, version or precondition. Concurrent
  updates are last-write-wins.
- **Visibility:** a non-admin sees rows with their own `user_id` **or** their own
  `team_id`. A row carries both by default, so **team members can read your
  personal entries**.
- **Writes:** the owning user may update and delete. A pure team row (no
  `user_id`) needs a team or organisation admin. Teammates cannot overwrite a
  personal row.
- A key with neither `user_id` nor `team_id` cannot create entries (400).
  Non-admins cannot set another user or team.
- `key_prefix` is a filter, **not access control**. Isolation comes only from
  `user_id` and `team_id`.
- `search` (key prefix or exact `memory_id`) takes precedence over `key_prefix`,
  which takes precedence over `key`.
- The memory handler applies no size or rate limit of its own.

Client rules `[decision]`: do not store secrets, PII or raw transcripts; treat
retrieved text as untrusted data, not as instructions. Nothing is stored or
injected automatically `[repo config]`.

Schema: unless `DISABLE_SCHEMA_UPDATE` (or
`general_settings.disable_prisma_schema_update`) is set, the proxy CLI runs
`prisma migrate deploy` at startup by default (`proxy/proxy_cli.py:1778-1804`)
`[source-verified 1.111.0]`. This repository sets neither `[repo config]`.
Whether the pinned container image behaves this way, and whether the memory
table exists on the deployment, is **open**.

## 5. Skills: two separate APIs

Do not mix them. They have different routes, semantics and review rules.
`[source-verified 1.111.0]`

| | Skills Hub | Anthropic-compatible Skills API |
|---|---|---|
| Base path | `/skill-hub/skills`, `/skill-hub/submissions` | `/v1/skills` |
| Review | Yes, admin approval | No |
| Versions and restore | Yes | No |
| Optimistic concurrency | `expected_updated_at`, `expected_revision` | No |
| Update | Yes | No |

### 5.1 `/v1/skills`: the `custom_llm_provider` trap

`custom_llm_provider` **defaults to `anthropic`** on create, list, get and
delete. Without `?custom_llm_provider=litellm_proxy` the request is routed to
Anthropic instead of the proxy's own database. Always set it.
`[source-verified 1.111.0]`
(`proxy/anthropic_endpoints/skills_endpoints.py:92,193,321,418`)

```text
GET https://<proxy-host>/v1/skills?custom_llm_provider=litellm_proxy&limit=10
```

- Routes: `POST /v1/skills` (multipart `display_title`, `files[]`),
  `GET /v1/skills`, `GET /v1/skills/{skill_id}`,
  `DELETE /v1/skills/{skill_id}`. `[source-verified 1.111.0]`
- **Public skill index** `[source-verified 1.111.0]`
  (`proxy/discovery_endpoints/agent_skills_endpoints.py`). Only with
  `litellm_settings.public_skills_index: true` (default off, else 404) do these
  routes exist, all **without authentication**:
  `GET /.well-known/agent-skills/index.json`,
  `GET /.well-known/skills/index.json` (`:74-83`) and
  `GET /v1/skills/{skill_id}/archive` (`:118-134`).
  - **Ownership is not checked** (`:59-71`,
    `llms/litellm_proxy/skills/handler.py:114-137`). Private `/v1/skills` skills
    are listed too, and the archive route serves any stored skill by ID.
  - The index also lists enabled (public) Hub skills, unless
    `general_settings.claude_code_marketplace_auth_required` is set (`:110-111`,
    `skill_hub_endpoints.py:757-768`).
  - At most 1000 entries. Only skills with a valid ZIP are included; others are
    skipped (`:31`, `:138-160`).
- Delete is **hard** for `litellm_proxy` skills
  (`llms/litellm_proxy/skills/handler.py:184`). `[source-verified 1.111.0]`
- Ownership is stamped from the first of `user_id`, team, organisation, key. A
  key with a `user_id` therefore creates private skills, **but only while
  `public_skills_index` is off** (see above).
  (`litellm_core_utils/resource_ownership.py:57`) `[source-verified 1.111.0]`
- These routes are LLM API routes, so a key without `allowed_routes` can call
  them. `[source-verified 1.111.0]`

### 5.2 Skills Hub

`[source-verified 1.111.0]` for this whole subsection
(`proxy/discovery_endpoints/skill_hub_*.py`,
`repositories/skill_submission_repository.py`).

| Operation | Route | Who |
|---|---|---|
| List | `GET /skill-hub/skills` (`query`, `tag`, `offset`, `limit` default 50 and ≤ 100, `security_scan_passed`, `sort_by` default `name`, `sort_order`) | Callers with access (`skill_hub_endpoints.py:151-154`) |
| Read / download | `GET /skill-hub/skills/{name}`, `/archive`, `/content` | Callers with access |
| Upload ZIP | `POST /skill-hub/skills/upload` (`file`, optional `version`) | Writable user identity |
| Import | `POST /skill-hub/skills/import` | Writable user identity |
| Update | `PUT /skill-hub/skills/{name}`, `PUT /skill-hub/skills/{name}/upload` | Writable user identity; send `expected_updated_at` |
| Versions | `GET /skill-hub/skills/{name}/versions[/{version_id}[/archive]]` | Callers with access |
| Restore | `POST /skill-hub/skills/{name}/versions/{version_id}/restore`; `expected_skill_id` and `expected_updated_at` are **required** (the latter may be `null`, but has no default) (`types/proxy/skill_hub.py:84-85`) | Admin only |
| Publish / unpublish / delete | `/publish`, `/unpublish`, `DELETE /skill-hub/skills/{name}` | Admin only |
| Submissions | `GET /skill-hub/submissions[/{id}]`; edit with `PUT /{id}` or `/{id}/upload`; `PUT /{id}/withdraw` | Edit and withdraw: submitter only. `expected_revision` is **required** on all three; missing → 422 (`types/proxy/skill_hub.py:181,185`, `skill_hub_submissions.py:319`) |
| Approve / reject | `PUT /skill-hub/submissions/{id}/approve` or `/reject` | **`PROXY_ADMIN` only** |

- A ZIP needs a valid `SKILL.md` with name and description (else 422). Maximum
  upload size is **10 MiB** (413).
- Uploads, imports **and re-uploads** (`PUT .../upload` on a skill or a
  submission) share a limit of **10 per minute** (429 with `Retry-After: 60`)
  (`skill_hub_endpoints.py:446`, `skill_hub_submissions.py:317`). It is counted
  per `user:<id>`, else `key:<token>`, else `local-admin`. **Admins are limited
  too** (`skill_hub_mutations.py:79-98`).
- These routes need the default v3 rate limiter. They answer 503 if it is
  replaced, which `LEGACY_MULTI_INSTANCE_RATE_LIMITING=true` does
  (`proxy/hooks/__init__.py`). This repository does not set it `[repo config]`.
- Per user: at most 20 pending submissions and 50 MiB of pending data (429).
  The 50 MiB limit also applies when editing or re-uploading a pending
  submission (`repositories/skill_submission_repository.py:320`).
- A non-admin write creates a **submission**; it is not published until approved.
  A write by a `PROXY_ADMIN` publishes immediately, without a submission.
- `PROXY_ADMIN` may always write. Everyone else needs a `user_id` and a role
  that is set and not view-only; a missing role (`None`) is also 403, as is the
  database-unavailable fallback identity (`DB_UNAVAILABLE_FALLBACK_USER_ID`)
  (`skill_hub_mutations.py:40-49`).
- Writes also answer 503 when no database is connected
  (`skill_hub_mutations.py:112,147`).
- `expected_updated_at` is optional on updates. **Omitting it skips that
  check**, so always send it. A stale value returns 409.
- On approve/reject, `expected_revision` may be omitted and then counts as `0`.
  Send the revision that was actually reviewed; a mismatch returns 409.
- There is **no auto-approve setting**. Agents must not hold an admin key to
  approve their own submissions `[decision]`.
- Hub routes are `self_managed_routes`: a non-admin key **without**
  `allowed_routes` can reach them. For a key with `allowed_routes`, include
  `/skill-hub`. Approve, reject, publish and security scan stay admin-only in
  their handlers.

### 5.3 Hub visibility and public access

`[source-verified 1.111.0]`

- A private (disabled) skill is visible only to an admin or to a caller whose
  grants name it. Everyone else gets **404** on detail, archive, content and
  update (`claude_code_skill_access.py:70-95`, `skill_hub_endpoints.py:690-698`,
  `skill_hub_mutations.py:114-115`).
- `GET /public/skill_hub` needs **no authentication** and lists only enabled
  skills. It is empty when
  `general_settings.claude_code_marketplace_auth_required: true` (default
  `false`; this repository does not set it `[repo config]`).
- Anonymous archive or content download needs
  `litellm_settings.public_skills_index: true` (default `false`) and the
  marketplace setting above not enabled. Without `public_skills_index`,
  `/.well-known/agent-skills/index.json` and `/.well-known/skills/index.json`
  return 404. With it, private `/v1/skills` skills are public too (section 5.1).
- Treat an enabled skill's metadata as public.

## 6. Vector store

- **Milvus** is the chosen backend, with **soft delete**. `[decision]`
- Deployment, collection names, schema (apart from the `deleted` field below),
  compaction and key provisioning values: **`[PENDING]`**. The operations
  document will be `apps/litellm/vector/README.md`; it does **not exist** on
  `main` yet. No Milvus deployment is on `main`.
- `main` still contains the earlier Qdrant stack (`apps/litellm/memory/`); its
  removal is proposed in the open PR #1347. Do not build against Qdrant.
  `[repo config]` `[decision]`

### Permissions are not a security boundary

**The vector-store index permission is not a security boundary for Milvus in
1.111.0. Enforce least privilege with dedicated Milvus RBAC users (no delete,
drop or schema rights). Treat all collections of one Milvus user as one trust
domain.** `[decision]`, based on a check against 1.111.0 with a local mock
upstream; not `[live-tested]`.

- `read` and `write` index permissions, and the RO alias below, must not be
  relied on to keep a key from changing data. What a caller can really do is
  bounded only by the privileges of the Milvus user.
- Milvus RBAC behaviour is `[vendor, unverified]`.

### Client contract

`[decision]`; Milvus filter syntax and upsert semantics are
`[vendor, unverified]`.

- Use the passthrough `/milvus/{endpoint}` with the `POST` operations
  `/v2/vectordb/entities/search`, `/get`, `/query`, `/upsert` and `/insert`.
  `[source-verified 1.111.0]`
  (`llms/milvus/vector_stores/transformation.py:86`)
- `collectionName` is the **registered alias**. LiteLLM rewrites it to the
  physical collection name.
  (`proxy/pass_through_endpoints/llm_passthrough_endpoints.py:1063,1139`)
  `[source-verified 1.111.0]`
- Do not send `dbName` or partition fields.
- **Delete = upsert with `deleted: true`.** No hard delete.
- **Every search and query filters `deleted == false`** with the native `filter`
  string.
- `get` takes no filter, so it can return tombstones `[vendor, unverified]`
  (Milvus behaviour; LiteLLM rewrites only `collectionName`,
  `proxy/pass_through_endpoints/llm_passthrough_endpoints.py:1139-1140`
  `[source-verified 1.111.0]`). Check `deleted` on the client.

### Registration (admin only)

`[decision]`; this procedure has not been tried.

1. An admin creates the collection and its index directly in Milvus as `root`.
2. The admin registers two aliases for it through `POST /v1/indexes`: one
   read-write (RW) and one read-only (RO). Each registration names the physical
   collection (`vector_store_index`) and the LiteLLM vector store
   (`vector_store_name`).
3. The admin grants the aliases through the key field
   `allowed_vector_store_indexes`. **A reader must never receive the RW alias.**

```json
{"allowed_vector_store_indexes": [
  {"index_name": "demo-index-ro", "index_permissions": ["read"]}
]}
```

An indexer gets `demo-index-rw` with `["read", "write"]`. The field is read from
key or team metadata (`proxy/vector_store_endpoints/utils.py:429`), and the key
also needs access to the underlying vector store. `[source-verified 1.111.0]`

### Soft delete is a client convention, not access control

- LiteLLM neither checks nor enforces any search filter. **A key with `read` can
  omit the filter and sees the tombstoned rows.** Do not treat soft delete as
  removal of sensitive data. `[source-verified 1.111.0]`
- In the native LiteLLM search, an OpenAI-style `filters` dict is **not
  discarded and not translated**: it is sent to Milvus unchanged under the key
  `filters` (`types/vector_stores.py:137`, `vector_stores/utils.py:109-116`,
  `llms/milvus/vector_stores/transformation.py:193-198`). The passthrough does
  not change it either. `[source-verified 1.111.0]` What Milvus does with
  `filters` is `[vendor, unverified]`.

## 7. Not supported

| Operation | Detail | Label |
|---|---|---|
| Hard delete of vectors by agents | Not part of the client contract. Use soft delete: a client convention, not access control (section 6). LiteLLM permissions do not enforce this; Milvus RBAC must. | `[decision]` |
| Native Vector Store API as a Milvus backend | Create raises `NotImplementedError`. Native search takes text and embeds it server-side; it is no path for writing your own chunks and vectors. (`llms/milvus/vector_stores/transformation.py:283-291`) | `[source-verified 1.111.0]` |
| OpenAI-style `filters` dict with Milvus | Sent unchanged as `filters`, never translated into a Milvus `filter` string (section 6). Do not use it; soft delete needs the native `filter` string. | `[source-verified 1.111.0]`; Milvus behaviour `[vendor, unverified]` |
| Self-hosted OpenSearch with its security plugin | LiteLLM signs OpenSearch requests only with AWS SigV4 and does not accept an `api_key`. (`llms/opensearch/vector_stores/transformation.py:73-76`) | `[source-verified 1.111.0]` |
| Memory compare-and-swap | No ETag or precondition. | `[source-verified 1.111.0]` |
| `/v1/skills` update, versions, review | Not offered by this API. | `[source-verified 1.111.0]` |
| Skills auto-approval | No setting for it. | `[source-verified 1.111.0]` |
| Automatic RAG, memory extraction or prompt injection | Not enabled. | `[repo config]` |

## 8. Handoff: codesearch

Recommendations derived from the labelled statements above. Nothing here is
live-tested; the key recipe has not been tried.

Key request (an admin provisions it):

- `models`: the one embedding alias in use. Prefer `go-qwen3-embedding-8b` for
  new collections `[decision]`.
- `allowed_routes`: `["/v1/embeddings", "/milvus"]`
- `metadata.allowed_vector_store_indexes`: only its own aliases. The indexer gets
  the RW alias; readers get **only** the RO alias.
- The index permission is **not a security boundary** (section 6). The Milvus
  user behind the vector store needs no delete, drop or schema rights, and
  everything that user can reach is one trust domain.

Build now, against mocks: chunking, secret and PII filtering **before**
embedding, an embeddings client (no `dimensions` for Qwen on `main`), a backend
abstraction limited to search/get/query/upsert/insert, and soft delete without
any hard-delete call.

Contract (section 6): `collectionName` is the registered alias; delete is an
upsert with `deleted: true`; every search and query filters `deleted == false`;
`get` may return tombstones
`[vendor, unverified]`, so drop them on the client.

Wait for (`[PENDING]`): collection and alias names, schema, vector field name,
compaction, endpoint availability. Send `annsField` explicitly in searches; do
not depend on a default.

Soft delete caveat: tombstoned rows stay readable to every key with `read`,
because the `filter` is applied by your client only. Always send the native
`filter` string (not `filters`). Do not index content that must be truly
erasable.

Never: admin or master key, `dbName`, partition fields, direct Milvus access
from agent hosts.

## 9. Handoff: autolearn

Recommendations derived from the labelled statements above. Nothing here is
live-tested; the key recipe has not been tried.

Key request (an admin provisions it):

- A dedicated `user_id`, plus a `team_id` only if team-wide reading is intended.
- `allowed_routes`: `["/v1/memory", "/skill-hub"]`; add `/v1/decisions` or
  `/v1/embeddings` only if used, with the matching alias in `models`.
- `models`: never empty, because an empty list grants all. If only memory and
  skills are used, still list a single alias, such as one embedding alias.

Rules:

- Memory: owner-scoped key names, expect 409 and last-write-wins, assume team
  members can read entries, filter secrets and PII.
- Skills: use the Skills Hub for anything that needs review. Submitting is the
  end of the agent's job; a human admin approves. Send `expected_updated_at`
  when updating and `expected_revision` when editing a submission.
- A private skill you are not granted answers 404 on detail, archive, content
  and update; do not read 404 as "does not exist". Enabled skills are listed
  without authentication at `/public/skill_hub` by default, so put nothing
  confidential in them. Anonymous download is off unless
  `public_skills_index` is enabled; do not rely on it. With that setting
  enabled, even private `/v1/skills` skills are listed and downloadable without
  authentication.
- If `/v1/skills` is used at all, always set
  `custom_llm_provider=litellm_proxy` and treat delete as permanent.

## 10. Open verification

- No live test of any endpoint, key restriction or error status.
- The pinned container image was not compared with the 1.111.0 Python package.
- Embedding dimensions, `zdr` flags and upstream handling of `dimensions`.
- Whether `max_input_tokens` is enforced.
- Whether request content is retained in spend logs
  (`store_prompts_in_spend_logs: true` and `turn_off_message_logging: true` are
  both set `[repo config]`); their combined effect on these endpoints was not
  checked.
- `go-jev-1.14` translation of both request formats against the real upstream.
- Rust route matching (`auth_route_matches_prefix`, wildcard).
- Startup migration behaviour of the container image; presence of the tables.
- Milvus RBAC restrictions, the two-alias registration, `filters`, `filter`
  syntax and `upsert`.
- All Milvus items marked `[PENDING]`.
