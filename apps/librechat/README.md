# LibreChat on devnode

Independent stack; its databases are separate from LiteLLM.
Ingress: https://chat.s3tupw1zard.dev via existing Nginx wildcard and Traefik web entrypoint.
Images are versioned and digest-pinned in Compose; review changes before rollout.
No host ports, no public sign-up, no Docker socket. Mongo uses a dedicated readWrite user; root credentials are only in Mongo.
Pocket ID is the only login method; social registration provisions accounts from authorized IdP users.

## Setup and configuration (main deploys automatically)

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
   - chat-gpt-oss-20b
   - chat-gpt-oss-120b
   - rerank-v3.5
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
6. Verify DNS, TLS, Nginx wildcard, and the existing traefik Docker network. Confirm image digests and dependency health checks on staging; MongoDB stays within major 8; review its minor updates before rollout. Back up persistent volumes.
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

## Configured features

- RAG v0.9.1 lite + independent pgvector DB. The release includes owner-scoped document reads/deletes; JWT authentication shares LibreChat's existing JWT_SECRET. No published port; isolated DB and client networks. Embeddings use the new non-Go LiteLLM alias embedding-text-embedding-3-small (OpenRouter OpenAI text-embedding-3-small, 1536 dimensions). This costs money; add the alias to the existing restricted virtual key after it exists. The database is not the LiteLLM vector-store backend. Do not change embedding dimensions/model without rebuilding the index. Files are sent to the configured embedding provider: review privacy policy, never upload sensitive material without deciding that external processing is acceptable. RAG memory limits are initial caps, not measured requirements. Verify with representative file sizes; raise limits only if necessary.
- Admin Panel at https://chat-admin.s3tupw1zard.dev, OIDC only, secure cookies. Add Pocket ID redirect https://chat.s3tupw1zard.dev/api/admin/oauth/openid/callback. First authorized user is admin in a fresh single-tenant instance; restrict Pocket ID access before first sign-in. Prefer NetBird-only ingress for admin if possible; verify unauthorized and non-admin requests fail. Panel has no host port.
- Memory: opt-out available, 4000 stored tokens, 8000 recent input tokens, 10-message window, automatic extraction via paid chat-glm-5.3-flash. Provider availability and budget still apply.
- Schedules: one LibreChat process, one concurrent run, at most five schedules per user, one-hour minimum cadence, auto-disable after three failures. No unattended MCP authorization is enabled. Without Redis streams, scheduled agents requiring interactive approval or Ask User cannot run; leave those off. Do not scale replicas without reviewing shared Redis and checkpointer requirements. API budget still applies.
- Native web search: existing SearXNG via the Traefik shared Docker network; exact SSRF exception only for searxng:8080. Keenable public/keyless page fetch is an EXTERNAL service; only use with public web URLs, review its terms and availability. Reranking uses the Cohere-compatible adapter through LiteLLM, routing to OpenRouter mongodb/rerank-2.5-lite; search and scraping are unchanged. Reranking is paid. It is not Crawl4AI or fully self-hosted; swap to a supported self-hosted Firecrawl endpoint if required. Never send private URLs to it.
- Existing Crawl4AI MCP for direct crawling via /mcp/sse on the shared `crawl4ai` network created by Crawl4AI Compose, reusing /crawl4ai/CRAWL4AI_API_TOKEN from Infisical. No duplicate secret to create. Verify bearer auth on both SSE and message endpoints and private-network/SSRF rejection with synthetic tests before granting tool access. Do not add filesystem, shell, Docker, or privileged MCP servers. Disable this MCP if the pinned crawler does not pass these tests. No external MCP credentials are provisioned. Artifacts, agents, projects, skills and subagents use the native LibreChat implementation; verify UI availability and chosen models' tool support. Public artifact bundler/CDN remains upstream default.
- Required additional values in prod /librechat: RAG_POSTGRES_PASSWORD and ADMIN_PANEL_SESSION_SECRET, independently generated with openssl rand -hex 32. Keep existing secrets unchanged. Doco-CD also needs read access to the existing crawler token.
- Review pinned image manifests and scan before updates. Run docker compose config --quiet with synthetic values; test indexing/retrieval, cross-user isolation, RAG auth, memory opt-out, schedule limits and restart persistence, SearXNG results, Keenable extraction, MCP discovery/auth, OIDC callback, and admin role enforcement. No runtime tests have been executed.

## Code Interpreter: separate activation gate

LibreChat's open-source code interpreter is now maintained at https://github.com/LibreChat-AI/code-interpreter (release v1.11.0 reviewed). It is a sandbox service, not a standalone ClickHouse database. devnode previously experienced a KVM kernel panic with Android emulator. Do not register or auto-start this service in Doco-CD until a disposable/staging host passes KVM/libkrun tests. NsJail-only shares the host kernel and is not a production substitute for untrusted code. Start with one microVM, 2 vCPUs, 2048 MiB guest memory, 3–4 GiB estimated whole-stack budget; cap concurrency, runtime, file size, network access and worker memory; measure real idle/peak use. Use pinned upstream Compose files and images, JWT Ed25519 authentication with matching public key, LOCAL_MODE=false and a strong internal service token. Never mount Docker socket, host project files or production secrets; never expose sandbox/API/worker on public ingress. Keep JWT private key only in LibreChat. Test auth, tenant/file separation, denied network access, timeouts and KVM stability. If devnode fails, use a separate bare-metal or verified nested-KVM host. Only then add LIBRECHAT_CODE_BASEURL, JWT variables and enable interface.runCode and agent execute_code capability. Do not use the remote host-execution bridge for this use case.

References:
- https://www.librechat.ai/docs/configuration/rag_api
- https://www.librechat.ai/docs/configuration/admin_panel
- https://www.librechat.ai/docs/configuration/scheduled_chats
- https://www.librechat.ai/docs/configuration/tools/code_interpreter
- https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/web_search

## Model selection

The paid complexity router is `auto`; the free router is `auto-free`. The dedicated virtual key includes only the documented aliases, including the two Go coding models and the paid title model `chat-glm-5.3-flash`. Do not add an unrestricted wildcard. Both Go models are explicitly selected for coding/agent work only; ordinary chat, title generation and the routers do not use Go. OpenCode Go is designed for coding agents; do not use its allowance for unrelated general chat. The custom endpoint supplies its own User-Agent and LibreChat's conversation ID as `X-LiteLLM-Session-Id`. The existing gateway guard is unchanged; verify first-turn IDs are real, distinct across conversations, and stable across subsequent messages, with tool continuations and streaming. If the client supplies `new`, a missing ID or a generic/shared ID, do not consider Go integration ready; fix client-side conversation ID resolution rather than bypassing the guard. Verify paid title generation works even when free providers are rate limited. No paid provider can guarantee availability; credits and key budget must remain sufficient. Automatic memory, title generation and global summarization use paid chat-glm-5.3-flash.

See https://opencode.ai/docs/console/go/ and https://openrouter.ai/z-ai/glm-5.3-flash.

## Auto default, personal MCP and OpenRouter reranking

- `auto` is the soft default for new users and first in the custom model list. Model specs are not enforced; model selection, parameters and presets remain enabled. GPT-OSS-20B and GPT-OSS-120B are optional manual text models, not new router tiers. Existing users may retain their prior selection; explicitly choose LiteLLM / auto if the Agents endpoint is empty.
- Users may create personal remote MCP servers, with share/public disabled. Keep the existing narrowly scoped crawl4ai:11235 private-network exception; do not broaden SSRF exceptions or enable local command execution. Verify the USER role can create MCP servers and cannot share them. Restrict Pocket ID enrollment to trusted users.
- Global summarization (not the retired endpoint summarize field) uses GLM 5.3 Flash, trigger 80% of context, 10% reserve, up to 4096 summary tokens, retains 5 turns / 8000 tokens, prunes older large tool output. Memory and compaction are separate. Verify actual model context limits and long chat behavior.
- The LibreChat v0.8.9 agents SDK Cohere reranker sends model `rerank-v3.5` and accepts the full `COHERE_API_URL`. LiteLLM maps that compatibility alias to `mongodb/rerank-2.5-lite` via OpenRouter using the Cohere transport. No Cohere or Jina account required. The alias is deliberately not in the chat model selector. Add the three new aliases above to the existing dedicated LibreChat virtual key, ensure /v1/rerank is authorized, and keep the existing key budget. No new Infisical secret is needed. Deploy LiteLLM first, test the rerank request with synthetic documents, then deploy LibreChat. Verify the gateway and OpenRouter report the actual MongoDB model, results contain index and relevance_score, and search logs show reranking rather than silent fallback. Check actual reranking spend against OpenRouter Activity; Cohere-style LiteLLM cost metadata may not reflect OpenRouter billing. Do not rely on zero proxy-reported spend. Search queries and scraped chunks are sent to OpenRouter and its selected provider; use public data and review privacy policies. Live gateway/provider tests are still required before activation.

References: https://openrouter.ai/mongodb/rerank-2.5-lite and https://openrouter.ai/docs/api/api-reference/rerank/create-rerank
