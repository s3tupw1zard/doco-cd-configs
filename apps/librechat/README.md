# LibreChat on devnode

New independent stack; existing Morphic and LiteLLM DBs are untouched.
Ingress: https://chat.s3tupw1zard.dev via existing Nginx wildcard and Traefik web entrypoint.
LibreChat v0.8.9 pinned by digest; MongoDB and Meilisearch use upstream release tags (review and pin digests before rollout).
No host ports, no public sign-up, no Docker socket. Mongo uses a dedicated readWrite user; root credentials are only in Mongo.
Pocket ID is the only login method; social registration provisions accounts from authorized IdP users.

## Before merging (main deploys automatically)

1. In Infisical project 249698ea-20b9-43f5-9066-95a0af265dac, prod, create /librechat and the keys in .env.example. Grant the existing Doco-CD machine identity read access. Do not commit values.
2. Generate independent URL-safe hex values in a private terminal:
   - CREDS_KEY, JWT_SECRET, JWT_REFRESH_SECRET, OPENID_SESSION_SECRET, MEILI_MASTER_KEY, MONGO_ROOT_PASSWORD, MONGO_APP_PASSWORD: each separately with openssl rand -hex 32
   - CREDS_IV: openssl rand -hex 16
   - Keep these stable after deployment; Mongo init only runs on an empty database.
3. Create a confidential Pocket ID OAuth/OIDC client restricted to your account/allowed groups. Redirect URI: https://chat.s3tupw1zard.dev/oauth/openid/callback. Set OPENID_CLIENT_ID/SECRET and OPENID_ISSUER (actual Pocket ID issuer, not discovery URL). Verify unauthorized users cannot sign in. Do not use a publicly accessible unrestricted IdP client.
4. LITELLM_API_KEY must be a dedicated virtual key, NOT the master key. Give it a modest budget (e.g. USD 5/month) and only these aliases plus the three image aliases and decision classifier dependency:
   - auto-free
   - auto
   - go-deepseek-v4.1-flash
   - go-glm-5.3-flash
   - free-nemotron-lightning
   - free-ernie-5.5-flash
   - free-nemotron-super-vl
   - free-nemotron-ultra
   - chat-glm-5.3-flash
   - chat-glm-5.3
   - chat-deepseek-v4.1-flash
   - chat-deepseek-v4.1-flash-1017
   - chat-mimo-v2.6-flash
   - chat-mimo-v2.6-flash-mopd
   - chat-gpt-6-luna
   - chat-gpt-5.6-luna
   - image-recraft-v4.1-flash
   - image-flux-3-klein
   - image-muse
   - decision-jev-1.14
   - embedding-text-embedding-3-small
   If new aliases cannot be selected before rollout, create a restricted key using already-deployed chat aliases, then extend its allowlist after LiteLLM reconciles. Never use an unrestricted temporary key. Free-only users should get a separate key with only auto-free and its four dependencies (no paid or image models).
5. Existing /litellm/OPENROUTER_API_KEY is reused, no new LiteLLM secrets. Verify account credits and free-model limits. Review OpenRouter provider privacy/data policies before sending sensitive content.
6. Verify DNS, TLS, Nginx wildcard, and the existing traefik Docker network. Confirm image digests and dependency health checks on staging; Mongo/Meili tags are intentionally matching upstream v0.8.9 Compose, not yet digest-pinned. Back up persistent volumes.
7. Check LiteLLM Auto Router availability in Admin UI (Complexity, not Capability/Fuse). auto-free uses local heuristics only; auto uses deployed Jev 1.14 with heuristic fallback, not Go. Both reclassify new user turns; no paid fallback for free. If the installed license/slot limits reject a router, do not merge until resolved. Existing DB-managed aliases must not conflict with these file-managed names.

## Validation before activation

Use synthetic credentials with docker compose config --quiet, then staging deployment and test both routers with synthetic messages, including tool continuation, vision, 429, classifier failure, and verify spend/provider in LiteLLM. Check /v1/decisions and /v1/systemone using decision-jev-1.14; never send it to chat completions. Test each image alias via /v1/images/generations (OpenRouter adapter maps to its chat image endpoint), then LibreChat agent image tool (default Flux). Recraft/Flux/Muse availability and parameter compatibility must be tested; the three are not ordinary chat models. Check login, chat streaming, title generation, history search, upload, restart persistence and auth rejection. Free tier availability varies; no paid fallback is configured. Check the free models still have zero pricing at OpenRouter and that provider-reported spend is zero.
 
RAG, Admin Panel, memory, scheduled chats, web search and Crawl4AI MCP are configured below. No direct OpenRouter API key is stored in LibreChat. Code execution remains disabled until a separate KVM safety review.

References:
- https://github.com/LibreChat-AI/LibreChat/tree/v0.8.9
- https://www.librechat.ai/docs/configuration/dotenv
- https://docs.litellm.ai/docs/proxy/auto_routing
- https://docs.litellm.ai/docs/decisions/providers
- https://openrouter.ai/collections/free-models/

## Additional features (same draft)

- RAG v0.9.1 lite + independent pgvector DB. The release includes owner-scoped document reads/deletes; JWT authentication shares LibreChat's existing JWT_SECRET. No published port; isolated DB and client networks. Embeddings use the new non-Go LiteLLM alias embedding-text-embedding-3-small (OpenRouter OpenAI text-embedding-3-small, 1536 dimensions). This costs money; add the alias to the existing restricted virtual key after it exists. The database is not the LiteLLM vector-store backend. Do not change embedding dimensions/model without rebuilding the index. Files are sent to the configured embedding provider: review privacy policy, never upload sensitive material without deciding that external processing is acceptable. RAG memory limits are initial caps, not measured requirements. Verify with representative file sizes; raise limits only if necessary.
- Admin Panel at https://chat-admin.s3tupw1zard.dev, OIDC only, secure cookies. Add Pocket ID redirect https://chat.s3tupw1zard.dev/api/admin/oauth/openid/callback. First authorized user is admin in a fresh single-tenant instance; restrict Pocket ID access before first sign-in. Prefer NetBird-only ingress for admin if possible; verify unauthorized and non-admin requests fail. Panel has no host port.
- Memory: opt-out available, 2000 stored tokens, 4000 recent input tokens, automatic extraction via free-nemotron-lightning. No paid model fallback; free rate limits can affect extraction.
- Schedules: one LibreChat process, one concurrent run, at most five schedules per user, one-hour minimum cadence, auto-disable after three failures. No unattended MCP authorization is enabled. Without Redis streams, scheduled agents requiring interactive approval or Ask User cannot run; leave those off. Do not scale replicas without reviewing shared Redis and checkpointer requirements. API budget still applies.
- Native web search: existing SearXNG via the Traefik shared Docker network; exact SSRF exception only for searxng:8080. Keenable public/keyless page fetch is an EXTERNAL service; only use with public web URLs, review its terms and availability. No external reranker or paid search API. It is not Crawl4AI or fully self-hosted; swap to a supported self-hosted Firecrawl endpoint if required. Never send private URLs to it.
- Existing Crawl4AI MCP for direct crawling via /mcp/sse on the already-created morphic-crawler network, reusing /crawl4ai/CRAWL4AI_API_TOKEN from Infisical. No duplicate secret to create. Verify bearer auth on both SSE and message endpoints and private-network/SSRF rejection with synthetic tests before granting tool access. Do not add filesystem, shell, Docker, or privileged MCP servers. Disable this MCP if the pinned crawler does not pass these tests. No external MCP credentials are provisioned. Artifacts, agents, projects, skills and subagents use the native LibreChat implementation; verify UI availability and chosen models' tool support. Public artifact bundler/CDN remains upstream default.
- Add two values in prod /librechat: RAG_POSTGRES_PASSWORD and ADMIN_PANEL_SESSION_SECRET, independently generated with openssl rand -hex 32. Existing twelve values stay unchanged. Doco-CD also needs read access to the existing crawler token.
- New images use upstream release tags confirmed in their publish workflows; verify manifests, resolve digests and scan before merge. Run docker compose config --quiet with synthetic values; test indexing/retrieval, cross-user isolation, RAG auth, memory opt-out, schedule limits and restart persistence, SearXNG results, Keenable extraction, MCP discovery/auth, OIDC callback, and admin role enforcement. No runtime tests have been executed.

## Code Interpreter: separate activation gate

LibreChat's open-source code interpreter is now maintained at https://github.com/LibreChat-AI/code-interpreter (release v1.11.0 reviewed). It is a sandbox service, not a standalone ClickHouse database. devnode previously experienced a KVM kernel panic with Android emulator. Do not register or auto-start this service in Doco-CD until a disposable/staging host passes KVM/libkrun tests. NsJail-only shares the host kernel and is not a production substitute for untrusted code. Start with one microVM, 2 vCPUs, 2048 MiB guest memory, 3–4 GiB estimated whole-stack budget; cap concurrency, runtime, file size, network access and worker memory; measure real idle/peak use. Use pinned upstream Compose files and images, JWT Ed25519 authentication with matching public key, LOCAL_MODE=false and a strong internal service token. Never mount Docker socket, host project files or production secrets; never expose sandbox/API/worker on public ingress. Keep JWT private key only in LibreChat. Test auth, tenant/file separation, denied network access, timeouts and KVM stability. If devnode fails, use a separate bare-metal or verified nested-KVM host. Only then add LIBRECHAT_CODE_BASEURL, JWT variables and enable interface.runCode and agent execute_code capability. Do not use the remote host-execution bridge for this use case.

References:
- https://www.librechat.ai/docs/configuration/rag_api
- https://www.librechat.ai/docs/configuration/admin_panel
- https://www.librechat.ai/docs/configuration/scheduled_chats
- https://www.librechat.ai/docs/configuration/tools/code_interpreter
- https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/web_search

## Model selection and router rename

The existing paid complexity router is now `auto`; `auto-free` remains unchanged. Update the dedicated LibreChat virtual key: replace `auto-paid` with `auto` and add only `go-deepseek-v4.1-flash` and `go-glm-5.3-flash`; keep the existing paid title alias `chat-glm-5.3-flash`. Check other keys, teams, aliases, saved agent presets, existing conversations and DB-managed models for stale `auto-paid` references. Do not add an unrestricted wildcard or a compatibility alias. Both Go models are explicitly selected for coding/agent work only; ordinary chat, title generation and the routers do not use Go. OpenCode Go is designed for coding agents; do not use its allowance for unrelated general chat. The custom endpoint supplies its own User-Agent and LibreChat's conversation ID as `X-LiteLLM-Session-Id`. The existing gateway guard is unchanged; verify first-turn IDs are real, distinct across conversations, and stable across subsequent messages, with tool continuations and streaming. If the client supplies `new`, a missing ID or a generic/shared ID, do not consider Go integration ready; fix client-side conversation ID resolution rather than bypassing the guard. Verify paid title generation works even when free providers are rate limited. No paid provider can guarantee availability; credits and key budget must remain sufficient. Existing memory continues to use the free model. No new Infisical secrets are required.

See https://opencode.ai/docs/console/go/ and https://openrouter.ai/z-ai/glm-5.3-flash.
