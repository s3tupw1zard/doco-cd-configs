# LiteLLM cache investigation — historical evidence (2026-11-28)

Preserved from the LiteLLM README. These observations describe the versions and requests tested at the time; they are not current deployment guarantees. Current diagnostic commands remain in [LiteLLM README](../../apps/litellm/README.md).

### Upstream research (2026-11-28)

Official Go documentation requires a stable per-conversation
`x-opencode-session` and truthful client User-Agent; LiteLLM's native Go
adapter preserves an explicit header and maps `x-litellm-session-id`
when supplied. The current guarded configuration is consistent with
that design. Do not globally forward headers or synthesize affinity.

For the existing OpenCode v2 custom DeepSeek model, compare these
model-level compatibility fields against the native Go client:
`reasoningField: "reasoning_content"`, `requireReasoning: true`,
`maxTokensField: "max_tokens"`, and `streamUsage: true`.
The official model docs describe these fields, not a guarantee that
adding them changes cache behavior. Verify the client's existing
effective values first. Inspect `supportsPromptCacheKey` and whether
the native route emits `prompt_cache_key`; only enable the custom
route's field after confirming that the pinned LiteLLM adapter
accepts and forwards it and Go supports it. Never set a global or
static cache key. Do not add cache_control markers or cache TTLs
intended for other providers.

Test with one active agent, fixed reasoning effort, unchanged tools
and no dynamic system-prompt rewriting before adding parallel Leads,
subagents or plugins. OpenCode issue #61556 (duplicate of #61318)
reports overlapping parent and child requests sharing affinity and
losing cache. Do not rewrite parent affinity globally based on this
report; compare serial vs concurrent requests first. #58175 was
traced to local prompt rewriting, not a universal context threshold.
#63935 reports effort-related misses but follow-up measurements did
not reproduce a deterministic effort-in-cache-key effect. #50258
reports misses even with unchanged request bodies and affinity;
upstream cache misses cannot necessarily be fixed in LiteLLM.
These are issue reports, not verified results for this deployment.

As of this review, the published 1.112.0rc1 notes identify 1.111.0 as
the previous stable release. Keep the existing pinned stable image
and temporary reasoning workaround until a stable successor with
#52156 is verified. Re-run the wire test before upgrading.

Sources:
- https://docs.litellm.ai/docs/providers/opencode_go
- https://opencode.ai/docs/console/go/
- https://opencode.ai/de/docs/models/
- https://github.com/BerriAI/litellm/issues/33184 (OpenAI parameter forwarding bug; not proof of the same bug on Go)
- https://github.com/anomalyco/opencode/issues/61556
- https://github.com/anomalyco/opencode/issues/61318
- https://github.com/anomalyco/opencode/issues/58175
- https://github.com/anomalyco/opencode/issues/63935
- https://github.com/anomalyco/opencode/issues/50258
- https://docs.litellm.ai/release_notes/v1.112.0rc1/v1-112-0-rc-1


### Observed live baseline (2026-11-28, devnode)

User-run six-call non-streaming comparison on the deployed proxy:

| Round | Direct input / cached | Proxy input / cached | Direct hit | Proxy hit |
| --- | ---: | ---: | ---: | ---: |
| 1 (cold) | 3268 / 0 | 3269 / 0 | 0% | 0% |
| 2 | 3281 / 3200 | 3282 / 3200 | 97.53% | 97.50% |
| 3 | 3294 / 3200 | 3295 / 3200 | 97.15% | 97.12% |

Warm aggregate: 6400 / 6575 direct, 6400 / 6577 proxy; approximately
0.03 percentage points apart. All six reported allowance/list_cost
ratios are 1.2; this is an observation, not a billing rule to hardcode.
The lane-specific synthetic prefix differs, so the one-token difference
cannot be attributed to proxy transformation. The result confirms cache
reads through the deployed proxy for this workload, not full production
request parity. No change to session guard, routing, cache keys, TTL or
reasoning transport is justified by this baseline. The DeepSeek YAML now
explicitly advertises supports_prompt_caching as model metadata; this
does not turn on a response cache or increase upstream hits.

### Streaming billing metadata (2026-11-28)

The user-run long-prefix streaming comparison reported 68,096 cached
tokens in both warm lanes: 68,175 total input direct (99.884%) and
68,177 through LiteLLM (99.881%). Go list_cost and allowance were
present on the direct stream but absent from the proxy diagnostic
output. This is not evidence of increased quota consumption.

In the pinned LiteLLM 1.111.0 source, the streaming chunk builder
explicitly notes that usage.opencode remains on the original chunks
while assembled Usage keeps declared fields. The streaming handler
extracts provider-reported cost from those original chunks for
internal accounting, then constructs a final usage chunk from the
assembled response. That explains why token counts can survive
without the original Go billing block. Internal spend and standard
usage.cost must be checked separately from Go allowance; neither is
a substitute for the actual Go quota. No allowance multiplier should
be inferred or hardcoded.

The live diagnostic now also reports usage_cost and the locations of
any Go metadata observed anywhere in the stream, including earlier
events. The new offline tests cover this distinction. Repeat with
--compare --stream (six calls) if further evidence is needed. The
new tests have not yet been executed in this environment.

The repository Traefik service has no response-body transformation
or buffering middleware configured for LiteLLM. The Nginx example
disables proxy buffering and request buffering; it is not proof of
the installed API vhost configuration. To isolate the ingress,
compare a small streaming request directly to 127.0.0.1:4000 from
inside the LiteLLM container with the same test via the normal HTTPS
origin. Use a restricted proxy key, a synthetic prompt, and
stream_options.include_usage=true. Never publish port 4000 or print
credentials/full response bodies. If both omit usage.opencode,
Nginx and Traefik cannot be responsible for this omission.

No production proxy or gateway settings are changed by this
diagnostic. An upstream fix should preserve the request-scoped
provider billing block in the final usage object without replacing
standard costs, logging secrets, changing affinity, or duplicating
requests. Verify the fix against the pinned version and a candidate
successor before upgrading; avoid a local monkey patch.

References:
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/litellm_core_utils/streaming_chunk_builder_utils.py#L1443-L1450
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/litellm_core_utils/streaming_handler.py#L2341-L2358
- https://github.com/BerriAI/litellm/blob/v1.111.0/litellm/litellm_core_utils/streaming_handler.py#L2717-L2732
- https://github.com/BerriAI/litellm/issues/48937


