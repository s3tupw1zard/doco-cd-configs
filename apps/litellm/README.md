# LiteLLM deployment and migration

Do not start alongside the existing LiteLLM on port 4000. Back up and migrate its database first; reuse its master key, salt and database password. Do not attach a PostgreSQL 15 data directory to PostgreSQL 16. Verify all model IDs and endpoints against live provider catalogs; this config is a candidate based on the prior design. Verify the guard rejects missing session headers and that actual upstream headers survive streaming/tool requests. Go models are only for personal coding-related traffic; general chat and research use chat-* models. Create separate virtual keys for clients.

Infisical Production /litellm: LITELLM_MASTER_KEY, LITELLM_SALT_KEY, POSTGRES_PASSWORD, OPENCODE_GO_API_KEY, OPENROUTER_API_KEY, OPENAI_API_KEY. Never commit actual values.

The deployment is now registered in .doco-cd.main-devnode.yaml. Before merging the activation PR, ensure all required Infisical entries exist and the previous installation has been backed up and migrated or stopped. Doco-CD tracks main and will attempt deployment automatically after merge.

## Pocket ID SSO
Native generic OIDC, free for up to five SSO users according to LiteLLM documentation. No OAuth proxy or enterprise license required within that limit.

Create a confidential OIDC client in https://id.s3tupw1zard.ovh with exact redirect URI https://api.s3tupw1zard.dev/sso/callback, PKCE S256, and access restricted to your intended administrator group. Do not enable public client or unrestricted group access.

In Infisical prod /litellm add GENERIC_CLIENT_ID and GENERIC_CLIENT_SECRET from Pocket ID. Run `bash scripts/generate-secrets.sh --infisical litellm --apply --prompt` (without --fresh for migration). Existing values are kept. Endpoint URLs and proxy base URL are configured in Infisical; scopes remain in Compose. The provisioning script creates missing non-secret defaults, but never overwrites existing entries.

Verify discovery from devnode:
```sh
curl -fsS https://id.s3tupw1zard.ovh/.well-known/openid-configuration | jq '{issuer,authorization_endpoint,token_endpoint,userinfo_endpoint,code_challenge_methods_supported}'
```
The expected endpoints are /authorize, /api/oidc/token, /api/oidc/userinfo. Live discovery could not be retrieved during authoring; adjust if INTERNAL_APP_URL or a different configuration changes them.

Before enabling, keep a verified local break-glass admin and test /fallback/login. OIDC sub is the stable user ID; assign admin role explicitly through existing admin access, do not grant all SSO users administrator permissions. Restrict Pocket ID client access. Test browser sign-in, logout, administrator role, and existing virtual-key API requests; no change to API-key auth or model routing is intended. The old standalone instance is not automatically migrated or stopped. Do not merge the activation PR until DB migration and routing are verified.

References: https://docs.litellm.ai/docs/proxy/admin_ui_sso and https://pocket-id.org/docs/setup/connect-an-app

## Local service connectivity and configuration
Required /litellm keys are exactly the entries in .doco-cd.main-devnode.yaml. In addition to existing credentials, UI_PASSWORD is the separate bootstrap UI password (use an existing value when migrating, or generate with --fresh only for new installs). UI_USERNAME defaults to admin via provisioning. Create and verify a named break-glass admin, then disable environment credential login when safe. STORE_MODEL_IN_DB enables Admin UI persistence; do not duplicate static YAML model names in the database. The native OpenCode Go provider selects its upstream endpoint per model; do not set OPENCODE_GO_API_BASE. SearXNG search tool searxng-search uses SEARXNG_API_BASE=https://search.s3tupw1zard.dev via the existing HTTPS reverse proxy. No separate host port or API token is required for this private SearXNG connection. Search is explicit, not an automatic fallback. Verify /v1/search/searxng-search with a restricted virtual key. Crawl4AI is not a native LiteLLM search provider; it retains host loopback and a separate Morphic network; do not add an unused URL or pretend a Firecrawl API key can connect to it.

Existing Infisical values are preserved by provisioning. Set /litellm/SEARXNG_API_BASE to https://search.s3tupw1zard.dev manually if it still points to Docker DNS. Verify DNS, TLS and routing from the LiteLLM container.

## Low-cost direct OpenAI models

Create OPENAI_API_KEY in Infisical prod /litellm before merging this branch; use a restricted OpenAI project API key, not a LiteLLM master key or a ChatGPT subscription token. The existing provisioning script prompts for it; never commit the value. Both chat-gpt-6-luna and chat-gpt-5.6-luna use the native openai provider directly, not OpenRouter or OpenCode Go. GPT-6 Luna defaults to reasoning_effort none for tool calling via Chat Completions (Morphic); GPT-5.6 Luna uses the same low-cost default. Do not interpret this as a hard per-request budget or a restriction on client-supplied parameters. Standard short-context input/cached input/output prices per million tokens as of 2026-11-28: GPT-6 Luna $0.10/$0.01/$0.50; GPT-5.6 Luna $0.20/$0.02/$1.20. Long contexts and higher service tiers may cost more. No expensive fallback models are added. Add these aliases to existing restricted Morphic virtual keys explicitly if desired; do not grant go-* access. Test streaming and tool calling using a restricted key after deployment; account-level model access and the pinned LiteLLM runtime were not tested.

The branch uses LiteLLM's native opencode_go provider with os.environ/OPENCODE_API_KEY. Compose now exposes that environment variable from the existing OPENCODE_GO_API_KEY secret; no new OpenCode secret is needed.

References: https://developers.openai.com/api/docs/models/gpt-6-luna and https://developers.openai.com/api/docs/models/gpt-5.6-luna

## OpenCode Go: session affinity and cache verification

The pinned LiteLLM 1.111.0 native provider resolves the upstream protocol from its model catalog. OPENCODE_GO_API_BASE was removed from Compose, Doco-CD and provisioning; the old Infisical entry can be deleted after deployment (not required). Keep the existing OPENCODE_GO_API_KEY. The guard sends the original User-Agent and x-opencode-session (preferred), x-session-affinity or explicitly provided x-litellm-session-id, mapped to x-opencode-session. It never generates session IDs, forwards client credentials, or uses a request/trace ID. The optional x-opencode-client is copied unchanged if valid. OpenCode 2.3.2 already sends affinity headers, including parent/fork affinity. Other clients must provide a truthful client User-Agent and stable caller session header. Go is for coding-agent traffic only; use separate restricted virtual keys for go-* and chat-* models. Keep forward_client_headers_to_llm_api=false.

All eight configured Go IDs are listed in the OpenCode model catalog on 2026-11-28; context/output limits in tokens: DeepSeek V4.1 Flash 1,000,000/384,000; MiMo V2.6 Flash 1,048,576/131,072; GLM 5.3 Flash and GLM 5.3 1,000,000/131,072; Qwen 3.8 Flash 1,000,000/131,072; Qwen 3.7 Plus 1,000,000/65,536; MiniMax M3 and LongCat 2.0 1,000,000/131,072. All list reasoning and tool calling. These are provider maximums, not recommended client context budgets. Do not guess reasoning variants, cache rates or protocol overrides; verify them against the provider-specific catalog and the pinned LiteLLM model info. Explicit Go effort declarations below override generic capability defaults. Account privacy/region settings may restrict available models. Keep model selection unchanged. Disable Go Extra Usage in the OpenCode Console if you want a hard subscription-only limit.

After deployment, run a real OpenChamber coding session using a restricted LiteLLM key and the same go-* model for multiple turns. Keep a stable prompt prefix and affinity; inspect the LiteLLM spend log and OpenCode session usage for cached input/read/write tokens, including streaming/tool calls. Compare with a direct Go session using a comparable prefix. Cache hits depend on model, prefix, upstream routing, TTL and compaction; there is no guarantee on every turn. The OpenCode Console remains authoritative for actual subscription quotas. Test missing and invalid session headers with a local mock or a controlled request (must reject before inference). For model metadata from the deployed image:
```sh
docker exec litellm python -c 'import litellm; from litellm.llms.opencode.common_utils import go_api_base; ids="deepseek-v4.1-flash mimo-v2.6-flash glm-5.3-flash glm-5.3 qwen3.8-flash qwen3.7-plus minimax-m3 longcat-2.0".split(); [(print(m,go_api_base(None,m), {k:v for k,v in litellm.model_cost.get("opencode_go/"+m,{}).items() if k in ("max_input_tokens","max_output_tokens","supports_reasoning","supports_function_calling","supports_prompt_caching","supported_endpoints")})) for m in ids]'
```

## OpenRouter price catalog and spend

LiteLLM 1.111.0 reads the provider-reported usage.cost for OpenRouter (including streaming usage when provided), rather than requiring a static map for actual spend. The public OpenRouter /api/v1/models JSON is additionally read at proxy callback initialization by openrouter_prices.py, with a bounded response and timeout. Only configured OpenRouter models are registered in the normal provider model catalog, preserving other provider rows and native cost reporting; no deployment custom pricing is configured. The rates describe default list pricing and may differ from routed/discounted actual cost. On catalog failure the proxy continues with native LiteLLM data. Refresh occurs on proxy restart, not for each request. No third-party full-map override is used (CloudPrice offers one but could change unrelated provider routing/capability metadata). No new credentials are required. Verify /model/info and a non-streaming and streaming OpenRouter call in the live proxy; compare spend with OpenRouter Activity. A streaming request should request usage; cost may be logged on completion instead of being available in initial response headers. Do not treat an absent cost or zero estimate as proof of a free request.

References:
- https://opencode.ai/docs/console/go
- https://models.opencode.ai/providers/opencode-go/
- https://github.com/anomalyco/opencode/blob/v2.3.2/packages/core/src/session/model-request.ts
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/llms/opencode/common_utils.py
- https://docs.litellm.ai/docs/providers/openrouter
- https://openrouter.ai/api/v1/models
- https://cloudprice.net/content/about

## Temporary OpenCode Go reasoning workaround (LiteLLM 1.111.0)

Native OpenCode Go Chat Completions rejects or drops reasoning_effort in 1.111.0 (upstream issue #51871, fixed by PR #52156, listed in 1.112.0rc1). Allow only reasoning_effort in the five configured OpenAI-compatible Go chat deployments: DeepSeek V4.1 Flash, MiMo V2.6 Flash, GLM 5.3 Flash, GLM 5.3 and LongCat 2.0. Keep drop_params=false, no default effort, and no protocol overrides. The caller chooses the effort; upstream support and valid levels remain model-specific. Qwen3.8 Flash, Qwen3.7 Plus and MiniMax M3 use the native Messages transformation and are deliberately unchanged; the upstream fix does not modify that path. The allowance is temporary: remove it after deploying a stable LiteLLM release containing #52156 and validating native reasoning. The Compose config-revision label forces proxy recreation so its bind-mounted configuration is reloaded.

Run the existing offline tests and the new wire smoke test against the installed LiteLLM SDK (dummy API key, loopback mock upstream, no real model calls):

```sh
python3 -m unittest discover -s apps/litellm/tests
docker exec -i -e LITELLM_LOCAL_MODEL_COST_MAP=True -e DO_NOT_TRACK=True -e LITELLM_TELEMETRY=False litellm python - < apps/litellm/tests/smoke_go_reasoning.py
```

Then test OpenChamber with DeepSeek low/high and verify no UnsupportedParamsError. A mock wire test proves forwarding, not that every effort level has distinct effects for each upstream model. For any native Messages model, inspect its actual supported variants rather than forcing an OpenAI wire parameter onto the Messages endpoint. Existing OpenRouter/OpenAI deployments, pricing, session guard, secrets and model aliases stay unchanged.

References: https://github.com/BerriAI/litellm/pull/52156 and https://docs.litellm.ai/release_notes/v1.112.0rc1/v1-112-0-rc-1

## Go-specific reasoning discovery

The OpenCode Go provider records in models.dev (dev branch, reviewed 2026-11-28) describe reasoning controls independently of OpenAI-compatible defaults. For each existing Go alias, declare the exact discrete effort list in model_info.reasoning_effort_levels. LiteLLM 1.111.0 resolves this explicit list before its inferred flags (which otherwise include medium/high) and exposes supported_reasoning_efforts via /model_group/info. An explicit empty list means no catalog-declared discrete effort levels, not that reasoning itself is unavailable. No default effort is pinned. The catalog records note that some capability claims have not been verified with a Go subscription; treat this as metadata, not a live behavioral test.

| Alias | Catalog-declared effort levels | Other controls |
| --- | --- | --- |
| go-deepseek-v4.1-flash | low, high, max | — |
| go-mimo-v2.6-flash | none declared | reasoning supported |
| go-glm-5.3-flash | low, high, max | — |
| go-glm-5.3 | low, high, max | — |
| go-qwen3.8-flash | low, medium, xhigh | thinking toggle/budget (Messages) |
| go-qwen3.7-plus | none declared | thinking toggle/budget (Messages) |
| go-minimax-m3 | none declared | thinking adaptive/disabled (Messages) |
| go-longcat-2.0 | none declared | thinking toggle (Chat Completions); catalog marks model deprecated |

"none declared" is not the literal effort "none". The existing Chat Completions allowlist for LiteLLM 1.111.0 is retained; do not confuse parameter transport with the model's advertised variants. LiteLLM can normalize an unsupported effort against declared deployment levels (default rounding up), so clients should only send the listed values. No manual rounding override is added. Native Messages controls are not represented as generic effort variants; translation of the Qwen3.8 Flash levels over Chat Completions needs live verification. The legacy SDK smoke test verifies parameter transport, not the advertised effort sets.

OpenChamber custom providers may use a local model configuration rather than /model_group/info. If the UI still lists medium, edit the existing model's reasoning levels in OpenChamber (DeepSeek and both GLMs: low, high, max), remove stale local overrides, and refresh discovery if the client supports LiteLLM metadata. Do not re-create credentials or grant more model access. For OpenCode v2, capabilities.reasoning.effort is the corresponding exact client-side field. Generic OpenAI-compatible discovery can otherwise invent low/medium/high. Keep the original session headers and cache behavior unchanged.

After deployment, validate metadata using the existing restricted virtual key. Use /model_group/info (not only /v1/models); do not paste credentials into logs or shell history. The following test prompts without echoing the key and compares the exposed sets:
```sh
python3 apps/litellm/tests/check_go_reasoning_metadata.py https://api.s3tupw1zard.dev
```
If the key is not authorized for model-group metadata, use an authorized admin account/key in a secure terminal. Validate OpenChamber selection and a coding request with each actually needed level. This check makes only a metadata request, no inference. Existing DB-managed duplicate aliases or stale client overrides must be checked separately if metadata differs.

Sources:
- https://github.com/anomalyco/models.dev/tree/dev/providers/opencode-go/models
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/litellm_core_utils/reasoning_effort_capability.py
- https://opencode.ai/docs/models/
- https://github.com/openchamber/openchamber/blob/main/packages/docs/content/docs/providers.mdx

## Go Plus embeddings and Jev

The Console model switches are not the Go subscription catalog. Go and Go
Plus document the same auxiliary model selection; Plus has the larger
shared allowance. Qwen3 Embedding 8B ($0.01/M input), text-embedding-3-small
($0.02/M), and Jev 1.14 ($0.042/M input, free output) are configured.
Gemini Embedding 2 ($0.20/M) is deliberately omitted. Console-only models
are not configured, and no pay-as-you-go Console fallback is permitted.
Auxiliary models use list prices, without a Go discount; Go Plus has a
$40 monthly equivalent limit for these models, shared with other Go
usage. The provider's usage endpoint is authoritative; proxy spend
estimates are not subscription allowance or actual balance charges.
Besides the monthly limit, a 5-hour limit (20 % of it) and a weekly limit
(50 % of it) apply. Disable Extra Usage if a hard subscription-only limit
is desired.

LiteLLM removes usage.cost and billing_source from /v1/embeddings and
/v1/decisions responses. The billing source of these requests is visible
only in the OpenCode Console.

Zero data retention (ZDR): both embedding models, Qwen3 Embedding 8B and
text-embedding-3-small, are listed with zdr:false. Jev 1.14 is listed with
zdr:true and limited_regions.

LiteLLM 1.111.0 does not have native Go embedding or Decisions adapters.
Use explicit OpenAI-compatible embedding transport at
https://opencode.ai/inference/go/openai/v1 and the TypeSafe adapter at
https://opencode.ai/inference/go/systemone (appends /v1/systemone).
The exact auxiliary aliases are exempt from the session requirement;
upstream chat routing is unchanged. The chat guard now also applies to a
comma-separated model list with any go-* name. Each auxiliary alias
serves only its own API: embeddings for the two embedding aliases,
/v1/decisions or /v1/systemone for Jev. Other endpoints, including chat,
are rejected with 400, as is any comma-separated or list model value which
contains an auxiliary alias. A client fallback target naming an auxiliary
alias (fallbacks, context_window_fallbacks, content_policy_fallbacks, also
inside router_settings_override) is rejected with 400 on every request, and
auxiliary requests lose all client fallbacks. If the model or a fallback
target is a go-* name, a fallback entry setting api_key, api_base, base_url,
extra_headers, headers or provider_specific_header is rejected with 400.

Prompt/response storage in the spend database is temporarily enabled globally for diagnostics. Key-level overrides may still disable it. The guard continues to remove the client header litellm-disable-message-redaction. Request metadata such as IP address or user email may also be logged.

For every model, custom_llm_provider is rejected with 400, at top level and in
fallback entries, because it sends a server-side key to another provider's
endpoint. Only skills, containers and video routes without a model keep it,
since LiteLLM sets it there itself.
Client api_key on the normal chat path and extra_body are deliberately not
touched. The guard removes caller-supplied api_key, headers,
extra_body and provider_specific_header and sends the fixed User-Agent
litellm-auxiliary/1.0. The Qwen alias additionally accepts the dimensions
parameter. Existing
OPENCODE_API_KEY is reused. No additional upstream credentials.
The Go Jev alias serves Decisions/System One, not chat. The separate OpenRouter Jev deployment classifies requests for the paid `auto` router.

Create a restricted virtual key with the three explicit auxiliary
aliases; never give a client the proxy master key. Add individual aliases
to existing restricted client keys only if required.

Setting allowed_routes requires proxy admin permission, so run this once
from a secure terminal. Replace the placeholder; do not store real keys in
files or shell history:

```sh
read -rsp "LiteLLM admin key: " ADMIN_KEY; echo
curl -sS https://<proxy-host>/key/generate \
  -H @<(printf 'Authorization: Bearer %s\n' "$ADMIN_KEY") \
  -H "Content-Type: application/json" \
  -d '{
    "key_alias": "<client-name>-auxiliary",
    "models": ["go-qwen3-embedding-8b", "go-text-embedding-3-small", "go-jev-1.14"],
    "allowed_routes": ["/v1/embeddings", "/v1/decisions"]
  }'
unset ADMIN_KEY
```

The response contains the new key; handle it as a secret. List only the
aliases the client needs, but never send an empty models list: empty means
all models. Do not set key_type llm_api, which grants all LLM API routes,
including chat. With these routes the key cannot call /v1/systemone, the
unprefixed /embeddings and /decisions paths or /model/info.

Verify the live
Go catalog at https://opencode.ai/inference/go/v1/models and run the smoke
test on a staged proxy before merging (main auto-deploys):
```sh
python3 apps/litellm/tests/smoke_go_auxiliary.py https://api.s3tupw1zard.dev
```
The smoke test performs two small embeddings and one decision request.
It prints the vector dimensions; --dimensions MODEL=N (or SMOKE_DIMENSIONS)
checks them. --negative expects the guard's own 400 for an auxiliary alias
on the wrong allowed route, and a 401/403 key-scope rejection for a foreign
model. The restricted key above is stopped by auth on chat, which proves
nothing about the guard; chat and comma-list cases therefore need --guard-key,
a temporary second key without allowed_routes whose models are the three
auxiliary aliases and go-glm-5.3-flash. Delete it after the test. Without
--guard-key those cases are printed as NOT TESTED.
Confirm real token usage in the responses and the Go Plus billing source in
the Console. Check /model/info for model modes and rates. Test with restricted
keys and ensure auxiliary aliases are not usable for chat completions.
The guard was checked with a local LiteLLM 1.111.0 and a loopback mock
upstream; the deployed image and the Go account have not been tested.

### Persistent memory and vectors

LiteLLM 1.111.0 already has PostgreSQL-backed /v1/memory CRUD. No new
database or global memory switch is necessary. Clients must explicitly
store and retrieve scoped records; this does not extract or inject
memories automatically. Use a dedicated user/team identity and
project-prefixed keys; test isolation. Never persist secrets or raw
session/tool transcripts by default. Retrieved text is untrusted data.

The separate pgvector backend below is available for manual registration.
LiteLLM's native PostgreSQL-backed /v1/memory CRUD remains unchanged.
No automatic RAG, semantic response caching or prompt injection is enabled.
This preserves Go prompt caching and avoids unintended cross-project
retrieval. No existing database changes.

References:
- https://opencode.ai/docs/console/go/
- https://opencode.ai/docs/console/api/inference/
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/llms/typesafe/decisions/transformation.py
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/proxy/memory/memory_endpoints.py


## Cache regression investigation (DeepSeek Go)

A lower provider cache-hit ratio is not evidence of changed prices. Do not
enable LiteLLM response/semantic caching, Redis, global client-header
forwarding, or static/shared session identifiers as a workaround. The
existing guard and native provider remain in place until wire evidence
justifies a narrowly scoped change. The following tests are diagnostic,
not evidence that the live deployment already preserves the cache.

### P0 — Full proxy wire test (zero provider calls)

From the repository root on a Docker host with the pinned image already
available locally, run the following using an isolated disposable container.
The command uses only loopback, synthetic credentials and a read-only
checkout. Do not pass production environment variables or mount production
databases.

```sh
docker run --rm --pull never --network none \
  -v "$PWD/apps/litellm:/diagnostics:ro" \
  --entrypoint python \
  ghcr.io/berriai/litellm:1.111.0@sha256:ce00096d012719d58c52cecfa373f7c6256dd1b0ff08f6fa607e10e9628f1f46 \
  /diagnostics/tests/smoke_go_cache_affinity.py
```

The test starts a separate LiteLLM proxy using the YAML DeepSeek deployment
and actual session guard, with a local HTTP mock replacing Go. It checks
caller-supplied parent affinity, User-Agent, upstream authentication,
untrusted header exclusion, tool-call history, streaming usage, direct
synthetic Chat Completions body parity and rejection before inference.
It intentionally does not exercise Nginx/Traefik, production database
state, the actual OpenChamber client, or the live upstream cache.
A strict payload mismatch requires investigation; a semantically
equivalent wire change is not automatically a cache defect.

### P1 — Check active deployment metadata (no inference)

```sh
python3 apps/litellm/tests/check_go_cache_live.py \
  https://api.s3tupw1zard.dev --metadata-only
```

The key is requested interactively without echo. Use an authorized
restricted key or admin key if /model/info requires it. Verify exactly one
matching deployment, native upstream model, context/output limits,
reasoning variants and prompt-caching metadata. If duplicates exist,
inspect the admin UI and reconcile YAML vs database entries deliberately;
do not delete all DB models or disable DB persistence. An unavailable
metadata field is not proof that the provider lacks a capability.

### P0 — Bounded direct-vs-proxy live comparison

```sh
python3 apps/litellm/tests/check_go_cache_live.py \
  https://api.s3tupw1zard.dev --compare
```

Requires explicit confirmation and both keys. At most six real calls,
three per route, low reasoning, max_tokens=64, no retries, synthetic
coding prompts, distinct stable affinities and append-only histories.
The first round is cold; compare subsequent rounds. The script prints
only usage metrics (including provider list cost and allowance when
numeric and exposed). Null is unavailable, not zero. If the provider
requires a supported coding client or rejects the diagnostic, stop;
do not spoof client identity. Compare OpenCode Console usage for actual
quota accounting. Do not extrapolate this small non-streaming sample to
all real sessions or claim it establishes the root cause.

### P1 — Real OpenChamber request parity

Use equivalent clean coding sessions with the native Go provider and
LiteLLM custom provider; keep model, effort, tool set, project, client
version, plugins, context budget and compaction settings aligned.
Inspect client requests and proxy outbound requests in a controlled
local test environment with synthetic data. Compare ordered messages,
tool definitions, reasoning history, cache-related body fields,
original affinity and effective upstream endpoint. Check for per-turn
prefix changes, fork affinity, tool-schema changes, and compaction.
Use ephemeral local comparisons or keyed fingerprints of synthetic
data; do not persist full prompts, headers, secrets or raw session IDs
in shared logs. Compare usage by session/route and note cold starts,
compactions and request count separately.

Decision gate: if the isolated wire test fails, fix only the proven
transformation/header issue and rerun. If only the live proxy path
underperforms, investigate reverse proxy/client and effective DB
deployments. If both routes underperform with equivalent prefixes,
investigate upstream routing/cache TTL. If the synthetic test passes
but real sessions differ, inspect client provider-specific settings
and plugins. Keep production settings unchanged until evidence supports
a fix. Retest against a stable LiteLLM release containing #52156
before removing the reasoning allowlist. No automatic rollout or
production inference is part of this change.


Historical upstream research and observed baselines are preserved in [the backlog evidence](../../docs/backlog/litellm-cache-2026-11-28.md).

### Next diagnostic: streaming and larger input

```sh
python3 apps/litellm/tests/check_go_cache_live.py \
  https://api.s3tupw1zard.dev --compare --stream
# Optional separate run; six calls with tenfold synthetic input:
python3 apps/litellm/tests/check_go_cache_live.py \
  https://api.s3tupw1zard.dev --compare --stream --long-prefix
```

The script requests SSE usage, reconstructs the assistant content and
reasoning for the next turn in memory, and prints warm token-weighted
cache rates per lane. Missing final usage/finish reason is reported as
a diagnostic failure, not a zero hit rate. It never writes raw prompts
or reasoning. A long prefix does not simulate a long-lived agent session
or parallel tool execution; test those separately. The updated streaming
mode still requires live validation.

### OpenCode v2 client-side configuration

The native Go-specific models.dev record declares
`compatibility = { reasoning_field = "reasoning_content" }`. OpenCode
documents that custom model entries may otherwise use generic capability
fallbacks. Merge the following into the existing custom provider's
`models.go-deepseek-v4.1-flash` entry in the effective OpenCode JSONC;
do not replace the provider, credentials, context limits, or agent
settings. Check the OpenChamber effective model configuration first.

```jsonc
{
  "compatibility": {
    "reasoningField": "reasoning_content",
    "requireReasoning": true,
    "maxTokensField": "max_tokens",
    "streamUsage": true
  }
}
```

These settings align the client wire format with DeepSeek's documented
reasoning field, required prior reasoning behavior, output limit field
and usage reporting. They are not a server-side cache fix. Do not set
supportsPromptCacheKey, cacheFormat, or cache TTL on this model merely
to try to improve the hit rate: the successful baseline uses session
affinity and no explicit prompt cache key. Preserve the user's existing
context and compaction budget for the initial comparison. Compare real
single-agent runs before testing concurrent Leads and plugin effects.

Sources:
- https://github.com/anomalyco/models.dev/blob/dev/providers/opencode-go/models/deepseek-v4.1-flash.toml
- https://opencode.ai/docs/models/


## PGVector vector-store backend

This stack adds PostgreSQL 16 + pgvector 0.8.7 in a separate persistent
volume and the official BerriAI/litellm-pgvector HTTP connector. The
gateway cannot use a raw PostgreSQL DSN as a pg_vector credential.
Its native pg_vector adapter expects the connector's base URL and bearer
key. Neither service has a host port or Traefik router. Separate internal
Docker networks isolate database traffic from the gateway. The connector
uses a non-superuser role, separate from the DB bootstrap administrator.
Existing gateway database and volume are not migrated or replaced.

### Prerequisites before merging (main auto-deploys)

- Create a dedicated LiteLLM virtual key restricted to the existing
  `go-text-embedding-3-small` alias, with an appropriate budget and no
  chat/model-admin permissions. Use it only for the connector. Do not
  use the master key. This embedding model uses 1536 dimensions, matching
  the upstream connector's Prisma schema. Go embeddings consume allowance.
  Do not change the embedding model/dimensions for an existing corpus
  without explicitly re-indexing it.
- From this branch, run the existing Infisical bootstrap script with
  `bash scripts/generate-secrets.sh --infisical litellm --apply --prompt`.
  It generates the three new secrets when absent, without --fresh or
  rotation of existing credentials. Supply the restricted embedding key
  when prompted for PGVECTOR_EMBEDDING_API_KEY. Never paste secrets into
  repository files. Verify all four secrets are present in prod /litellm:
  PGVECTOR_ADMIN_PASSWORD, PGVECTOR_DB_PASSWORD, PGVECTOR_SERVER_API_KEY,
  PGVECTOR_EMBEDDING_API_KEY. The two DB passwords must be URL-safe hex
  (as generated by the script).
- The official connector has no verified published image release. The
  Compose build uses the immutable upstream Git commit
  5bd8f3ab1fa9129e758a2c4b17ba1c6f3047ba24. Its upstream Dockerfile and
  requirements are dated (including LiteLLM SDK 1.74.3); pinning source
  alone does not pin all transitive dependencies. Before production
  rollout, build in an isolated staging environment, scan the resulting
  image/dependencies, resolve unacceptable findings, and verify Doco-CD
  can build the remote Git context. Do not merge this draft before this
  security/build gate passes. No fork or application patch is included.
- The connector starts with Prisma db push without --accept-data-loss;
  any destructive schema change must be handled explicitly. Initial DB
  credentials and extension are established only on first initialization.
  Changing an Infisical password does not rotate an existing DB role;
  perform a coordinated SQL password rotation instead.

### Register in LiteLLM

After successful deployment, create a credential in the LiteLLM Admin UI
with provider PG Vector (pg_vector), name pgvector-internal, API Base
`http://pgvector-api:8000` (without /v1) and API Key equal to
PGVECTOR_SERVER_API_KEY from Infisical. Do not enter the database password,
embedding key or master key in this credential. Under Tools > Vector Stores,
add a PG Vector store using that credential and its actual connector-created
store ID. The adapter appends /v1/vector_stores itself. The gateway's
STORE_MODEL_IN_DB setting is already enabled. Registration is manual; no
static registry or automatic file_search injection is introduced.

The connector supports creating/listing stores, inserting embeddings
(single/batch), and searching. Do not assume full OpenAI Files API,
vector-store deletion, or per-project access control from this connector.
Use separate store IDs per project and restrict the connector credential
to trusted administrators. Verify gateway authorization and project
isolation before using untrusted clients; the single connector bearer
key can access all its stores. The clients must explicitly ingest and
retrieve documents.

### Validation

Use Docker Compose config --quiet with synthetic URL-safe values (never
print rendered production secrets). Build and test in an isolated
staging project, not alongside production containers with the same
container names. Confirm the extension and vector_app role from the
database container, connector health and auth rejection, gateway DNS
resolution, create/list/search via the registered credential, and
embedding dimension 1536. Use synthetic content only. Check direct and
gateway search results, persistence across restarts and independent
backup/restore of the vector volume. No model routing, cache, or memory
settings change. The actual Docker build and API tests have not been run
during authoring.

References:
- https://docs.litellm.ai/docs/completion/knowledgebase
- https://github.com/BerriAI/litellm-pgvector/tree/5bd8f3ab1fa9129e758a2c4b17ba1c6f3047ba24
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/llms/pg_vector/vector_stores/transformation.py
- https://hub.docker.com/r/pgvector/pgvector/tags

## Temporary message logging

`litellm_settings.turn_off_message_logging` is temporarily false for the operator's diagnostics. This permits message content in applicable logging paths; it does not by itself enable every log sink. `general_settings.store_prompts_in_spend_logs` is also temporarily true: new eligible spend records can contain prompts and responses, including tool messages and arguments where captured. No new callbacks or external logging service are added. Treat container logs, debug output and any existing logging integrations as sensitive, limit access and retention, do not log credentials, and restore `turn_off_message_logging: true` and `store_prompts_in_spend_logs: false` plus a Compose revision bump after diagnostics. Disabling storage does not delete existing records. Review DB/UI overrides and key metadata; `metadata.store_prompts_in_spend_logs: false` on an existing OpenChamber key can override the global true. Enable it only on the intended diagnostic key if necessary; retain explicit false on restricted auxiliary keys. Verify with a synthetic OpenChamber request in the spend log detail view. Provider-private reasoning that never reaches LiteLLM cannot be recovered. Monitor database growth and restrict access to logs and backups. The caller redaction-opt-out guard remains unchanged. The paid router alias is `auto`.

## Lens: agent tracing and investigations

Lens v0.4.0 runs as `litellm-lens` with its own persistent ClickHouse
(`litellm-lens-clickhouse`, `lens_clickhouse` volume). The existing
gateway 1.111.1 supports the documented Lens integration (>=1.108.0).
The two services share a private API network; the database is attached
only to its private storage network. Neither service publishes a host
port. Lens is routed by Traefik at https://lens.s3tupw1zard.dev and
uses the existing gateway login. Host Nginx must restrict the route to
the trusted network as for the other private services. Do not expose
trace content publicly. Use a valid TLS certificate for the hostname.
The Lens image uses the upstream release tag; verify the image digest
before deployment and let Renovate pin it. ClickHouse uses the exact
upstream release manifest digest and Keeper/logging settings.

### Before merging (main automatically deploys)

1. In the **existing** LiteLLM UI, create a dedicated virtual key with
   access only to `chat-glm-5.3-flash` (the existing OpenRouter alias),
   no Go models, router aliases, admin rights, or unrelated fallbacks.
   Set a maximum budget of USD 3 per 30 days; verify model access and
   budget enforcement on the deployed version. This is separate from
   the Lens service token, signing secret, tracing credential and
   feedback plugin's read-only administrative credential.
2. Run the existing provisioning script **from this branch**:
   
   ```sh
   bash scripts/generate-secrets.sh --infisical litellm --apply --prompt
   ```
   
   The four new random credentials are generated only if missing, with
   no --fresh: LENS_ADMIN_TOKEN, LENS_CLICKHOUSE_PASSWORD,
   LITELLM_LENS_SERVICE_TOKEN and LENS_GATEWAY_SECRET. Enter the restricted
   analysis virtual key when asked for LENS_GATEWAY_API_KEY. Confirm all
   five exist in Production /litellm before merging. Existing credentials
   are not rotated. Doco-CD will otherwise fail to resolve the required
   secrets for the entire stack. Do not put keys in Git or logs.
3. Confirm private DNS, TLS and Nginx forwarding for the Lens hostname
   (existing wildcard routing can be reused if it meets the access
   restrictions). See the Traefik Nginx example. Confirm adequate free
   disk and RAM (Lens limit 2 GiB, ClickHouse limit 4 GiB). Back up the
   existing gateway DB; no migration or removal of existing volumes is
   intended. Verify the Lens image and run a staged Compose deployment
   before rolling out.

### Enable and verify

- After deployment, check both containers and
  `curl -fsS https://lens.s3tupw1zard.dev/health/ready`.
  Open the LiteLLM sidebar > Lens, verify gateway SSO and permissions.
  Also check direct Lens login and verify unauthenticated access to
  trace data is rejected. The health endpoint alone is not an auth test.
- Lens discovers analysis models via its restricted gateway key.
  In Settings > LiteLLM gateway / Analysis verify
  `chat-glm-5.3-flash` is available with valid price and token metadata.
  Do not enable a Go analysis model. Start with one manual investigation
  over synthetic data; check actual OpenRouter spend. Lens automatically
  configures discovered agents (upstream defaults hourly, 10 traces,
  USD 10/month per agent). Pause or reduce automatic schedules promptly,
  using a daily interval and small samples; total cap is the separate
  gateway key budget, not the per-agent setting. Do not send sensitive
  traces until the analysis data-sharing policy is acceptable.
- Trace retention starts at 7 days; monitor ClickHouse disk usage and
  back up its volume independently. Retention does not guarantee deletion
  of every derived finding, backup or externally processed copy.
  Never use `docker compose down -v` as a rollback.

### OpenCode v2 and OpenChamber

Use BerriAI's official OpenCode plugin (OpenCode >=2.3.2). For the
connected gateway use its HTTPS origin and the existing model key used
by OpenCode, not the standalone admin token:

```sh
opencode plugin add github:BerriAI/litellm-lens-plugins
# Set these in the actual OpenCode background service environment:
# LITELLM_LENS_OPENCODE_URL=https://api.s3tupw1zard.dev
# LITELLM_LENS_OPENCODE_API_KEY=<existing OpenCode LiteLLM model key>
opencode service restart
```

Leave experimental.openTelemetry and OTEL_EXPORTER_OTLP_* unset on v2
to avoid duplicate exports. Confirm a synthetic primary-agent task and
subagent appear with correct attribution in Lens.

For the read-only return path, follow
https://github.com/s3tupw1zard/opencode-lens-feedback (private repository).
Its baseUrl is https://api.s3tupw1zard.dev, not the Lens origin or /v1.
Configure the selected investigation IDs and a separate read-only proxy
admin credential in the OpenCode service. Never use the master key.
Test that feedback reaches primary and subagent prompts, does not create
new model calls, and OpenCode still works when Lens is unavailable.
OpenChamber needs no extra extension if it uses that OpenCode server.

Traces may contain source code, prompts, tool output and secrets.
Investigations transmit selected content through OpenRouter. Restrict
access, avoid collecting sensitive sessions, and verify provider data
retention controls before enabling production analysis.

References:
- https://docs.litellm.ai/docs/proxy/lens/deployment/litellm
- https://github.com/BerriAI/lens/blob/v0.4.0/deploy/lens/compose.yaml
- https://github.com/BerriAI/lens/blob/v0.4.0/docs/analysis.md
- https://github.com/BerriAI/lens/blob/v0.4.0/docs/opencode.md

## LibreChat rerank compatibility alias

`rerank-v3.5` is a dedicated rerank-only alias required by LibreChat's fixed Cohere request model name. The actual upstream is OpenRouter `mongodb/rerank-2.5-lite` via the Cohere-compatible transport at https://openrouter.ai/api/v1/rerank (the provider appends /v1/rerank). Uses the existing OPENROUTER_API_KEY; no Cohere key required. Add the alias and the two GPT-OSS chat aliases to the dedicated LibreChat virtual key, not unrelated clients. Verify /v1/rerank with a restricted key and synthetic documents before enabling LibreChat; confirm upstream ID, response indices/scores, and OpenRouter billing. The compatibility transport may not preserve OpenRouter usage.cost; reconcile spend separately. Existing Auto router tiers stay unchanged.
