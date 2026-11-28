# Private vector store

Qdrant is deliberately separate from the production LiteLLM deployment.
Doco-CD deploys this Compose file as the separate agent-vectors project. It publishes only a
loopback REST port, requires a separate API key, and persists data on
a named volume. No Traefik router, public port, or shared DB. Verify
the image digest for your platform before production deployment.
Qdrant v1.20.2 was the latest stable GitHub release when authored.

Before merging, create the folder /qdrant in Infisical prod and grant
the Doco-CD machine identity read access to that folder. Generate the
required secret in KEY=value format in a private terminal:
```sh
bash scripts/generate-secrets.sh qdrant
```
Alternatively, from the repository root, with INFISICAL_DOMAIN set to
the trusted HTTPS origin and a temporary provisioning token:
```sh
bash scripts/generate-secrets.sh --infisical qdrant
bash scripts/generate-secrets.sh --infisical qdrant --apply
```
The bootstrap creates only missing values and never rotates an existing
key. Merge triggers Doco-CD deployment; do not launch a second manual
Compose project. Check deployment logs, the persistent volume, and
loopback access with the configured API key after deployment.
Use a local client or SSH tunnel; don't publish port 6333 to the
Internet. The service API key is privileged; do not share it with
untrusted agents or unrelated users. Back up data, and test restoration.

Use the LiteLLM /v1/embeddings endpoint with a restricted virtual key,
prefer go-qwen3-embedding-8b for new collections. Discover actual output
dimensions from a live response, then create a cosine collection of
that size. Keep one embedding model and dimensionality per collection;
switching models requires re-embedding, even with equal dimensions.
Separate project collections (and access boundaries where necessary).
A compatible client must create/query collections, store reviewed
memory or indexed chunks, and retrieve only relevant records.

This is a client-side vector backend, NOT a native LiteLLM
/v1/vector_stores registration. The native LiteLLM pg_vector adapter
requires a separate OpenAI-compatible service; its reference
implementation currently has legacy dependencies and fixed vector
schema, so it is not deployed automatically. Qdrant's existence
alone does not give OpenCode memory. Configure a compatible memory
plugin or MCP client explicitly; keep credentials and project data
out of Git. Use read-only/scoped credentials where feasible.
Do not turn on semantic chat-response caching for coding tasks.
No automatic storage or retrieval is enabled.

Sources:
- https://qdrant.tech/documentation/security/
- https://docs.litellm.ai/docs/completion/knowledgebase
- https://github.com/BerriAI/litellm-pgvector
