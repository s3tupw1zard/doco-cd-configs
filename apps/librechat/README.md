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
   - auto-paid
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
   If new aliases cannot be selected before rollout, create a restricted key using already-deployed chat aliases, then extend its allowlist after LiteLLM reconciles. Never use an unrestricted temporary key. Free-only users should get a separate key with only auto-free and its four dependencies (no paid or image models).
5. Existing /litellm/OPENROUTER_API_KEY is reused, no new LiteLLM secrets. Verify account credits and free-model limits. Review OpenRouter provider privacy/data policies before sending sensitive content.
6. Verify DNS, TLS, Nginx wildcard, and the existing traefik Docker network. Confirm image digests and dependency health checks on staging; Mongo/Meili tags are intentionally matching upstream v0.8.9 Compose, not yet digest-pinned. Back up persistent volumes.
7. Check LiteLLM Auto Router availability in Admin UI (Complexity, not Capability/Fuse). auto-free uses local heuristics only; auto-paid uses deployed Jev 1.14 with heuristic fallback, not Go. Both reclassify new user turns; no paid fallback for free. If the installed license/slot limits reject a router, do not merge until resolved. Existing DB-managed aliases must not conflict with these file-managed names.

## Validation before activation

Use synthetic credentials with docker compose config --quiet, then staging deployment and test both routers with synthetic messages, including tool continuation, vision, 429, classifier failure, and verify spend/provider in LiteLLM. Check /v1/decisions and /v1/systemone using decision-jev-1.14; never send it to chat completions. Test each image alias via /v1/images/generations (OpenRouter adapter maps to its chat image endpoint), then LibreChat agent image tool (default Flux). Recraft/Flux/Muse availability and parameter compatibility must be tested; the three are not ordinary chat models. Check login, chat streaming, title generation, history search, upload, restart persistence and auth rejection. Free tier availability varies; no paid fallback is configured. Check the free models still have zero pricing at OpenRouter and that provider-reported spend is zero.
 
RAG, standalone code interpreter, admin-panel container and additional web search/MCP integrations are not deployed in this baseline. They require their own reviewed configuration. Do not confuse Meilisearch chat-history search with Internet search or vector retrieval. No direct OpenRouter API key is stored in LibreChat.

References:
- https://github.com/LibreChat-AI/LibreChat/tree/v0.8.9
- https://www.librechat.ai/docs/configuration/dotenv
- https://docs.litellm.ai/docs/proxy/auto_routing
- https://docs.litellm.ai/docs/decisions/providers
- https://openrouter.ai/collections/free-models/
