"""Live opt-in smoke test; tiny requests may consume Go allowance.

Optional checks:
  --dimensions MODEL=N  (or env SMOKE_DIMENSIONS="MODEL=N,MODEL=N") expects the
                        returned vector of MODEL to have N entries. The value is
                        only compared, not sent upstream.
  --negative            checks rejections. A misconfigured proxy may forward
                        these requests. Guard cases pass only on 400 with the
                        guard's own message; 401/403 fails, because auth
                        stopped the request before the guard. The foreign model
                        case checks the key scope, not the guard.
  --guard-key           with --negative, prompts for a second key without
                        allowed_routes, whose models are the three auxiliary
                        aliases and --chat-model. It is needed for the chat and
                        comma-list cases, which are otherwise NOT TESTED.
"""
import argparse
import getpass
import json
import os
import urllib.error
import urllib.request

EMBEDDING_MODELS = ("go-qwen3-embedding-8b", "go-text-embedding-3-small")
DECISION_MODEL = "go-jev-1.14"
GUARD_DETAIL = "This model does not serve this endpoint"


def parse_dimensions(items):
    expected = {}
    for item in items:
        model, _, size = item.partition("=")
        if model not in EMBEDDING_MODELS or not size.isdigit():
            raise SystemExit("Expected EMBEDDING_ALIAS=N, got " + repr(item))
        expected[model] = int(size)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base")
    parser.add_argument("--dimensions", action="append", metavar="MODEL=N")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--foreign-model", default="chat-deepseek-v4.1-flash",
        help="model the restricted key must not reach (default: %(default)s)")
    parser.add_argument("--guard-key", action="store_true")
    parser.add_argument("--chat-model", default="go-glm-5.3-flash",
        help="chat alias used in the comma-list case (default: %(default)s)")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    if not base.startswith("https://") and not base.startswith("http://127.0.0.1:"):
        raise SystemExit("Use HTTPS or a loopback HTTP proxy")
    expected = parse_dimensions(args.dimensions or
        [x.strip() for x in os.environ.get("SMOKE_DIMENSIONS", "").split(",") if x.strip()])
    key = getpass.getpass("Restricted LiteLLM key: ")
    guard_key = (getpass.getpass("Key without allowed_routes: ")
        if args.negative and args.guard_key else None)

    def post(path, body, token=key):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                     "User-Agent": "litellm-auxiliary-smoke/1.0"})
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.load(res)

    def failure(path, body, token):
        try:
            post(path, body, token)
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(errors="replace")
        return 200, ""

    def guard_rejects(label, path, body, token=key):
        code, detail = failure(path, body, token)
        assert code not in (401, 403), (
            label + ": auth stopped the request (" + str(code) + "), guard NOT tested")
        assert code == 400 and GUARD_DETAIL in detail, (label + ": not rejected by the guard", code)
        print("guard:", label, "-> 400", GUARD_DETAIL)

    for model in EMBEDDING_MODELS:
        result = post("/v1/embeddings", {"model": model, "input": ["test memory"]})
        vector = result["data"][0]["embedding"]
        assert isinstance(vector, list) and vector
        print(model, "dimensions:", len(vector))
        if model in expected:
            assert len(vector) == expected[model], (model, len(vector), expected[model])
    result = post("/v1/decisions", {"model": DECISION_MODEL,
        "input": "The build passed.", "questions": [{"type": "predicate",
        "name": "passed", "instructions": "Did the build pass?"}]})
    answer = result["answers"][0]
    assert answer["name"] == "passed"
    assert 0 <= answer["probability"] <= 1
    print(DECISION_MODEL, "passed probability:", answer["probability"])

    if args.negative:
        # Allowed routes, wrong alias: these reach the guard with either key.
        for model in EMBEDDING_MODELS:
            guard_rejects(model + " on /v1/decisions", "/v1/decisions",
                {"model": model, "input": "test", "questions": [{"type": "predicate",
                 "name": "passed", "instructions": "Did the build pass?"}]})
        guard_rejects(DECISION_MODEL + " on /v1/embeddings", "/v1/embeddings",
            {"model": DECISION_MODEL, "input": ["test"]})
        chat_cases = [(model + " on chat", model)
                      for model in (*EMBEDDING_MODELS, DECISION_MODEL)]
        chat_cases.append(("comma list on chat",
                           args.chat_model + "," + DECISION_MODEL))
        for label, model in chat_cases:
            if guard_key is None:
                print("NOT TESTED:", label, "(needs --guard-key)")
                continue
            guard_rejects(label, "/v1/chat/completions",
                {"model": model, "max_tokens": 1,
                 "messages": [{"role": "user", "content": "test"}]}, guard_key)
        code, _ = failure("/v1/embeddings",
            {"model": args.foreign_model, "input": ["test"]}, key)
        assert code in (401, 403), ("foreign model not stopped by key scope", code)
        print("key scope (not the guard):", args.foreign_model, "->", code)


if __name__ == "__main__":
    main()
