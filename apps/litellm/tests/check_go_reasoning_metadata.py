"""Read-only deployed metadata check; no model requests or paid usage."""
import getpass
import json
import sys
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

EXPECTED = {
    "go-deepseek-v4.1-flash": [
        "low",
        "high",
        "max"
    ],
    "go-mimo-v2.6-flash": [],
    "go-glm-5.3-flash": [
        "low",
        "high",
        "max"
    ],
    "go-glm-5.3": [
        "low",
        "high",
        "max"
    ],
    "go-qwen3.8-flash": [
        "low",
        "medium",
        "xhigh"
    ],
    "go-qwen3.7-plus": [],
    "go-minimax-m3": [],
    "go-longcat-2.0": []
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check(document):
    rows = document.get("data", [])
    if not isinstance(rows, list):
        raise ValueError("unexpected model-group response")
    groups = {row.get("model_group"): row for row in rows if isinstance(row, dict)}
    failures = 0
    for model, wanted in EXPECTED.items():
        row = groups.get(model, {})
        got = row.get("supported_reasoning_efforts")
        ok = isinstance(got, list) and set(got) == set(wanted)
        print(f"{'PASS' if ok else 'FAIL'} {model}: {got!r}; expected {wanted!r}")
        failures += not ok
    return failures


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: check_go_reasoning_metadata.py https://trusted-proxy-host")
    origin = sys.argv[1].rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise SystemExit("Supply the trusted HTTPS proxy origin only")
    key = getpass.getpass("LiteLLM key (hidden): ")
    if not key:
        raise SystemExit("Key required")
    request = Request(origin + "/model_group/info", headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("response too large")
        failures = check(json.loads(raw))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise SystemExit(f"Metadata check failed: {type(exc).__name__}; verify URL and key permissions") from None
    raise SystemExit(bool(failures))


if __name__ == "__main__":
    main()
