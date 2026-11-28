"""Opt-in, bounded live Go/Proxy cache comparison using synthetic coding prompts.

No credentials on command line, no transcripts, no redirects, no retries.
The OpenCode Console is authoritative for real allowance consumption.
"""
import argparse
import getpass
import json
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DIRECT = "https://opencode.ai/inference/go/openai/v1/chat/completions"
ALIAS = "go-deepseek-v4.1-flash"
MODEL = "deepseek-v4.1-flash"
AGENT = "litellm-go-cache-diagnostic/1.0"
ROUNDS = 3


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = build_opener(NoRedirect())


def origin(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise argparse.ArgumentTypeError("Supply the trusted HTTPS LiteLLM origin only")
    return value.rstrip("/")


def read_json(url, key, payload=None, affinity=None):
    headers = {"Authorization": "Bearer " + key, "User-Agent": AGENT,
               "Accept": "application/json"}
    if payload is not None:
        headers.update({"Content-Type": "application/json",
                        "x-opencode-session": affinity})
    req = Request(url, json.dumps(payload).encode() if payload is not None else None,
                  headers)
    try:
        with OPENER.open(req, timeout=120) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise SystemExit("Response exceeded diagnostic size limit")
            if payload is not None and payload.get("stream"):
                return parse_stream(raw)
            return json.loads(raw)
    except HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code}; stopped without retries or printing response body") from None
    except (URLError, TimeoutError):
        raise SystemExit("Connection failed; stopped without retries") from None


def parse_stream(raw):
    """Collect only the first choice and final usage; do not log content."""
    content, reasoning = [], []
    usage = None
    go = {}
    go_sources = set()
    finished = False
    for line in raw.decode("utf-8").splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        event = json.loads(data)
        if event.get("error"):
            raise SystemExit("Streaming error; stopped without printing provider body")
        if event.get("usage") is not None:
            usage = event["usage"]
            if isinstance(usage.get("opencode"), dict):
                go.update(usage["opencode"])
                go_sources.add("usage.opencode")
        if isinstance(event.get("opencode"), dict):
            go.update(event["opencode"])
            go_sources.add("opencode")
        for choice in event.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta") or {}
            if isinstance(delta.get("content"), str):
                content.append(delta["content"])
            if isinstance(delta.get("reasoning_content"), str):
                reasoning.append(delta["reasoning_content"])
            if choice.get("finish_reason") is not None:
                finished = True
    if not finished or usage is None:
        raise SystemExit("Stream did not provide a finish reason and usage; investigate stream transport")
    message = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    return {"choices": [{"message": message}], "usage": usage,
            "opencode": go, "_diagnostic_go_sources": sorted(go_sources)}


def metadata_check(base, key):
    result = read_json(base + "/model/info", key)
    rows = [r for r in result.get("data", []) if r.get("model_name") == ALIAS]
    print(json.dumps({"alias": ALIAS, "matching_deployments": len(rows)}))
    for row in rows:
        info = row.get("model_info") or {}
        params = row.get("litellm_params") or {}
        # Only explicitly approved public capability fields, never api_base,
        # deployment credentials, internal IDs or arbitrary metadata.
        fields = ("max_input_tokens", "max_output_tokens", "supports_reasoning",
                  "supports_prompt_caching", "supports_function_calling",
                  "reasoning_effort_levels", "supported_endpoints")
        print(json.dumps({"expected_native_model": params.get("model") == "opencode_go/" + MODEL,
                          "capabilities": {k: info[k] for k in fields if k in info}}))
    if len(rows) != 1:
        raise SystemExit("Unexpected deployment count; resolve alias duplicates before testing")
    if rows[0].get("litellm_params", {}).get("model") != "opencode_go/" + MODEL:
        raise SystemExit("Unexpected upstream model; resolve deployment mismatch first")


def metric(response):
    usage = response.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    total = usage.get("prompt_tokens")
    cached = details.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
    if total is not None and cached is not None and not 0 <= cached <= total:
        raise SystemExit("Inconsistent cache usage; check raw provider accounting locally")
    go = {**(response.get("opencode") or {}), **(usage.get("opencode") or {})}
    sources = response.get("_diagnostic_go_sources")
    if sources is None:
        sources = [name for name, value in (("usage.opencode", usage.get("opencode")),
                   ("opencode", response.get("opencode"))) if isinstance(value, dict)]
    return {"input_tokens": total, "cached_tokens": cached,
            "cache_hit_pct": round(100 * cached / total, 2) if total and cached is not None else None,
            "output_tokens": usage.get("completion_tokens"),
            "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "usage_cost": usage.get("cost") if isinstance(usage.get("cost"), (int, float)) else None,
            "go_metadata_sources": sources,
            "list_cost": go.get("list_cost") if isinstance(go.get("list_cost"), (int, float)) else None,
            "allowance": go.get("allowance") if isinstance(go.get("allowance"), (int, float)) else None}


def compare(base, proxy_key, direct_key, stream=False, long_prefix=False):
    # Distinct lanes avoid a shared warm prefix across routes. Keep each
    # lane's messages append-only and use equivalent synthetic workloads.
    seed = secrets.token_hex(8)
    lanes = [("direct", DIRECT, MODEL, direct_key),
             ("proxy", base + "/v1/chat/completions", ALIAS, proxy_key)]
    history = {}
    affinity = {}
    warm = {"direct": [], "proxy": []}
    for label, _, _, _ in lanes:
        affinity[label] = "cache-diagnostic-" + seed + "-" + label
        prefix = "Synthetic repository " + affinity[label] + "\n" + "\n".join(
            f"def example_{i}(value): return value + {i}  # synthetic code" for i in range(2000 if long_prefix else 200))
        history[label] = [{"role": "system", "content":
                           "You are reviewing synthetic Python. Respond with OK only."},
                          {"role": "user", "content": prefix}]
    for step in range(ROUNDS):
        for label, endpoint, model, key in lanes:
            messages = history[label]
            messages.append({"role": "user", "content": f"Review step {step + 1}. Reply OK."})
            payload = {"model": model, "messages": messages, "stream": stream,
                       "max_tokens": 64, "reasoning_effort": "low"}
            if stream:
                payload["stream_options"] = {"include_usage": True}
            response = read_json(endpoint, key, payload, affinity[label])
            values = metric(response)
            if step:
                warm[label].append(values)
            print(json.dumps({"lane": label, "round": step + 1, **values}), flush=True)
            message = response["choices"][0]["message"]
            # Preserve returned reasoning if present; do not print it.
            prior = {"role": "assistant", "content": message.get("content") or ""}
            if message.get("reasoning_content") is not None:
                prior["reasoning_content"] = message["reasoning_content"]
            messages.append(prior)
    for label, rows in warm.items():
        valid = all(r["input_tokens"] is not None and r["cached_tokens"] is not None for r in rows)
        total = sum(r["input_tokens"] for r in rows) if valid else None
        cached = sum(r["cached_tokens"] for r in rows) if valid else None
        print(json.dumps({"lane": label, "warm_input_tokens": total,
                          "warm_cached_tokens": cached,
                          "warm_cache_hit_pct": round(100 * cached / total, 3) if total else None}))
    print("Round 1 is cold. Compare rounds 2-3; null means unavailable, not zero.")
    print("This is a small synthetic sample, not proof of real OpenChamber request parity.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("proxy_origin", type=origin)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--metadata-only", action="store_true", help="No inference")
    mode.add_argument("--compare", action="store_true", help="Six billable calls maximum")
    parser.add_argument("--stream", action="store_true", help="Use SSE and request usage")
    parser.add_argument("--long-prefix", action="store_true", help="Tenfold synthetic input; more allowance")
    args = parser.parse_args()
    if not args.compare and (args.stream or args.long_prefix):
        parser.error("--stream and --long-prefix require --compare")
    if args.compare and input("Six real Go calls may consume allowance. Type YES: ").strip().upper() != "YES":
        raise SystemExit("Cancelled")
    proxy_key = getpass.getpass("LiteLLM key (hidden): ").strip()
    if not proxy_key:
        raise SystemExit("Key required")
    if args.metadata_only:
        metadata_check(args.proxy_origin, proxy_key)
        return
    direct_key = getpass.getpass("OpenCode Go key (hidden): ").strip()
    if not direct_key:
        raise SystemExit("Key required")
    compare(args.proxy_origin, proxy_key, direct_key, args.stream, args.long_prefix)


if __name__ == "__main__":
    main()
