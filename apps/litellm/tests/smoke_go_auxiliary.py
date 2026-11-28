"""Live opt-in smoke test; tiny requests may consume Go allowance."""
import getpass
import json
import sys
import urllib.request


def main():
    base = sys.argv[1].rstrip("/")
    if not base.startswith("https://") and not base.startswith("http://127.0.0.1:"):
        raise SystemExit("Use HTTPS or a loopback HTTP proxy")
    key = getpass.getpass("Restricted LiteLLM key: ")

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                     "User-Agent": "litellm-auxiliary-smoke/1.0"})
        with urllib.request.urlopen(req, timeout=60) as res:
            return json.load(res)

    for model in ("go-qwen3-embedding-8b", "go-text-embedding-3-small"):
        result = post("/v1/embeddings", {"model": model, "input": ["test memory"]})
        vector = result["data"][0]["embedding"]
        assert isinstance(vector, list) and vector
        print(model, "dimensions:", len(vector))
    result = post("/v1/decisions", {"model": "go-jev-1.14",
        "input": "The build passed.", "questions": [{"type": "predicate",
        "name": "passed", "instructions": "Did the build pass?"}]})
    assert result["answers"]
    print("go-jev-1.14: response received")


if __name__ == "__main__":
    main()
