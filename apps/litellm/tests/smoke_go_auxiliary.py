"""Live opt-in smoke test; tiny requests may consume Go allowance.

Optional checks:
  --dimensions MODEL=N  (or env SMOKE_DIMENSIONS="MODEL=N,MODEL=N") expects the
                        returned vector of MODEL to have N entries. The value is
                        only compared, not sent upstream.
  --negative            sends a chat request to every auxiliary alias and an
                        embedding request for a foreign model; both must be
                        rejected. A misconfigured proxy may forward them.
"""
import argparse
import getpass
import json
import os
import urllib.error
import urllib.request

EMBEDDING_MODELS = ("go-qwen3-embedding-8b", "go-text-embedding-3-small")
DECISION_MODEL = "go-jev-1.14"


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
    parser.add_argument("--foreign-model", default="chat-gpt-6-luna",
        help="model the restricted key must not reach (default: %(default)s)")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    if not base.startswith("https://") and not base.startswith("http://127.0.0.1:"):
        raise SystemExit("Use HTTPS or a loopback HTTP proxy")
    expected = parse_dimensions(args.dimensions or
        [x.strip() for x in os.environ.get("SMOKE_DIMENSIONS", "").split(",") if x.strip()])
    key = getpass.getpass("Restricted LiteLLM key: ")

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                     "User-Agent": "litellm-auxiliary-smoke/1.0"})
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.load(res)

    def rejected(label, path, body):
        try:
            post(path, body)
        except urllib.error.HTTPError as error:
            # 400 is the guard; 401/403 is a restricted key stopping earlier.
            assert error.code in (400, 401, 403), (label, error.code)
            print(label, "rejected:", error.code)
        else:
            raise AssertionError(label + " was not rejected")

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
        for model in (*EMBEDDING_MODELS, DECISION_MODEL):
            rejected("chat on " + model, "/v1/chat/completions",
                {"model": model, "max_tokens": 1,
                 "messages": [{"role": "user", "content": "test"}]})
        rejected("foreign model " + args.foreign_model, "/v1/embeddings",
            {"model": args.foreign_model, "input": ["test"]})


if __name__ == "__main__":
    main()
