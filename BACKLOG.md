# Infrastructure backlog

Current operational instructions belong in the root and application READMEs. This file tracks completed repository changes, retired components and outstanding operator work. A completed configuration change is not evidence of a successful live deployment.

## Completed repository changes

| Change | Reference |
| --- | --- |
| Previous devnode targets and retired stacks retained under `archive/` | Repository archive |
| Consolidated image update automation into Renovate; removed duplicate Dependabot version-update automation | Git history |
| Removed Qdrant vector stack; preserved LiteLLM native memory; later added separate PGVector HTTP connector | #1347, #1352, #1353; apps/litellm/ |
| Added LibreChat, RAG, Admin Panel, SearXNG/Crawl4AI MCP, OpenRouter image/chat/decision models and routing | [#1361](https://github.com/s3tupw1zard/doco-cd-configs/pull/1361) |
| Restricted LibreChat MongoDB to stable 8.x releases | [#1368](https://github.com/s3tupw1zard/doco-cd-configs/pull/1368) |
| Archived Morphic (Compose, README, old Doco-CD descriptor); removed active deployment, provisioning and Renovate entries | [#1369](https://github.com/s3tupw1zard/doco-cd-configs/pull/1369) |
| Added two Go coding aliases to LibreChat, paid title model, renamed auto-paid to auto, enabled message logging | [#1370](https://github.com/s3tupw1zard/doco-cd-configs/pull/1370) |
| Set LibreChat `auto` as the soft default; retained free model selection, parameters and presets; added OpenRouter GPT-OSS-20B/120B chat aliases | [#1383](https://github.com/s3tupw1zard/doco-cd-configs/pull/1383) |
| Switched automatic memory to GLM 5.3 Flash, increased memory limits and enabled global summarization and context pruning | [#1383](https://github.com/s3tupw1zard/doco-cd-configs/pull/1383) |
| Enabled personal MCP server creation; retained disabled sharing/public access and the scoped Crawl4AI address exception | [#1383](https://github.com/s3tupw1zard/doco-cd-configs/pull/1383) |
| Configured web search reranking via LiteLLM's Cohere-compatible adapter and OpenRouter MongoDB rerank-2.5-lite | [#1383](https://github.com/s3tupw1zard/doco-cd-configs/pull/1383) |

## Latest configuration changes

- Replace the former `morphic-crawler` network with the Compose-owned internal bridge `crawl4ai`; LibreChat references it externally. Existing default crawler network preserves outbound Internet access. No data/secret changes.
- Enable temporary global prompt/response storage in LiteLLM spend logs, with message logging already enabled. No new external log sink. Recreate proxy to load the change.
- Move historical cache research and measured baselines out of the LiteLLM README: [2026-11-28 evidence](docs/backlog/litellm-cache-2026-11-28.md).

## Incident: Meilisearch incompatible database (2026-11-30)

- Doco-CD deploy failed because Meilisearch v1.59.0 cannot open the persisted v1.35.1 database. Restore v1.35.1, preserving the existing volume and master key. The network creation race appeared on an earlier attempt, but subsequent attempts failed on Meilisearch health.
- Renovate may pin/refresh the digest of v1.35.1, but must not propose other engine versions. This intentionally blocks even patch releases: verify database compatibility and plan migration before updating the restriction. Review security fixes promptly; do not treat the pin as a permanent security policy.
- [ ] Verify restored service health, LibreChat HTTP availability and existing chat history/search. If needed, back up Meilisearch data before any further recovery. Do not delete the MongoDB or Meilisearch volumes.
- [ ] Plan Meilisearch upgrade with an authenticated dump from the old engine, fresh target volume, tested import and rollback. See https://specs.meilisearch.dev/specifications/text/0105-dumps-api.html. Do not enable unattended in-place migration merely to bypass the version check.

## Open operator tasks

- [ ] Confirm old Morphic containers are stopped. Preserve volumes and Infisical secrets; do not run down -v. See [archived Morphic configuration](archive/morphic/).
- [ ] Verify crawler network migration after merge: `docker network inspect crawl4ai`, crawler health at host loopback port 11235, LibreChat MCP auth and successful crawl. Retry LibreChat after the crawler if needed.
- [ ] Inspect old `morphic-crawler` network; remove only when unused. Do not disconnect any running container blindly. If a pre-existing `crawl4ai` network has no correct Compose ownership, inspect and resolve before deployment; do not delete blindly.
- [ ] Verify a synthetic OpenChamber request appears with prompt/response in LiteLLM spend log details; check any key-level false override and effective DB/UI settings.
- [ ] Review spend-log growth and access/backup retention. Restore both logging switches to privacy-preserving settings after diagnostics if desired; previous content remains until explicitly cleaned up.
- [ ] Check LibreChat Go conversation affinity and router/key allowlists, title generation, RAG document isolation, schedules and MCP authorization.
- [ ] Code Interpreter: separate staging/KVM safety gate; see [LibreChat README](apps/librechat/README.md#code-interpreter-separate-activation-gate).

Historical version references and migration rationale remain available in Git. Archived manifests intentionally retain their original network names and settings.
