"""Full proxy wire test, isolated mock upstream; no real keys or inference.

Run in the pinned image with --network none and a read-only checkout mount.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

ROOT = Path(__file__).resolve().parents[1]
ALIAS = "go-deepseek-v4.1-flash"
MODEL = "deepseek-v4.1-flash"
PROXY_KEY = "sk-synthetic-proxy-only"
UPSTREAM_KEY = "sk-synthetic-upstream-only"
AGENT = "opencode/2.3.2 synthetic-cache-test"
AFFINITY = "synthetic-parent-affinity"
TOOLS = [{"type": "function", "function": {"name": "lookup",
          "description": "Synthetic lookup", "parameters": {"type": "object",
          "properties": {"name": {"type": "string"}}, "required": ["name"]}}}]
BASE = [{"role": "system", "content": "Synthetic stable instructions."},
        {"role": "user", "content": "Look up alpha."}]
USAGE = {"prompt_tokens": 2048, "completion_tokens": 12, "total_tokens": 2060,
         "prompt_tokens_details": {"cached_tokens": 1920}}
CALL = {"id": "call_mock", "type": "function",
        "function": {"name": "lookup", "arguments": '{"name":"alpha"}'}}


class Mock(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.captured.append((self.path, dict((k.lower(), v) for k, v in
                                                      self.headers.items()), body))
        common = {"id": "chatcmpl-mock", "created": 1, "model": MODEL}
        if body.get("stream"):
            chunks = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "OK"},
                              "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"choices": [], "usage": USAGE},
            ]
            raw = "".join("data: " + json.dumps(dict(common, object="chat.completion.chunk", **c))
                          + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            media = "text/event-stream"
        else:
            message = {"role": "assistant", "content": None, "tool_calls": [CALL]}
            raw = json.dumps(dict(common, object="chat.completion",
                                  choices=[{"index": 0, "message": message,
                                            "finish_reason": "tool_calls"}], usage=USAGE))
            media = "application/json"
        raw = raw.encode()
        self.send_response(200)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_):
        pass


def request(base, body, headers, key=PROXY_KEY):
    req = Request(base + "/v1/chat/completions", json.dumps(body).encode(),
                  {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                   **headers})
    try:
        with urlopen(req, timeout=30) as res:
            return res.status, res.read().decode()
    except HTTPError as exc:
        return exc.code, ""


def body(model, messages, stream=False):
    result = {"model": model, "messages": messages, "tools": TOOLS,
              "reasoning_effort": "low", "max_tokens": 64, "stream": stream}
    if stream:
        result["stream_options"] = {"include_usage": True}
    return result


def verify_wire(record, expected, affinity):
    path, headers, actual = record
    assert path.endswith("/v1/chat/completions"), path
    assert headers.get("authorization") == "Bearer " + UPSTREAM_KEY
    assert headers.get("x-opencode-session") == affinity, "Affinity changed"
    assert headers.get("user-agent") == AGENT, "User-Agent changed"
    assert headers.get("x-opencode-client") == "synthetic-test"
    assert "cookie" not in headers and "x-untrusted-test" not in headers
    assert actual["model"] == MODEL
    for field in ("messages", "tools", "reasoning_effort", "stream"):
        assert actual.get(field) == expected.get(field), "Wire mismatch: " + field
    if expected["stream"]:
        assert actual.get("stream_options", {}).get("include_usage") is True


def wait_ready(proc, base):
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("Isolated proxy exited; inspect synthetic startup log")
        try:
            with urlopen(base + "/health/liveliness", timeout=1) as res:
                if res.status == 200:
                    return
        except (URLError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError("Isolated proxy did not become ready")


def main():
    production = yaml.safe_load((ROOT / "config.yaml").read_text())
    entry = next(e for e in production["model_list"] if e["model_name"] == ALIAS)
    assert entry["litellm_params"]["model"] == "opencode_go/" + MODEL
    assert production["general_settings"]["forward_client_headers_to_llm_api"] is False
    with ThreadingHTTPServer(("127.0.0.1", 0), Mock) as mock, tempfile.TemporaryDirectory() as tmp:
        mock.captured = []
        thread = threading.Thread(target=mock.serve_forever, daemon=True)
        thread.start()
        upstream = "http://127.0.0.1:" + str(mock.server_port)
        entry["litellm_params"].update(api_base=upstream + "/v1", api_key=UPSTREAM_KEY)
        # Only the actual Go deployment and guard are used; never inherit real
        # DB, pricing callbacks, auth, external services or model credentials.
        settings = production["litellm_settings"]
        config = {"model_list": [entry], "general_settings": {
            "master_key": PROXY_KEY, "forward_client_headers_to_llm_api": False},
            "litellm_settings": {"callbacks": ["opencode_guard.proxy_handler_instance"],
                                 "drop_params": settings["drop_params"],
                                 "num_retries": 0, "turn_off_message_logging": True},
            "router_settings": {"num_retries": 0, "fallbacks": []}}
        tmp = Path(tmp)
        shutil.copy(ROOT / "opencode_guard.py", tmp)
        (tmp / "config.yaml").write_text(yaml.safe_dump(config))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = "http://127.0.0.1:" + str(port)
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "PYTHONPATH": str(tmp),
               "LITELLM_LOCAL_MODEL_COST_MAP": "True", "DO_NOT_TRACK": "True",
               "LITELLM_TELEMETRY": "False", "NO_PROXY": "127.0.0.1,localhost"}
        with (tmp / "proxy.log").open("w+") as log:
            proc = subprocess.Popen(["litellm", "--config", str(tmp / "config.yaml"),
                                     "--host", "127.0.0.1", "--port", str(port)],
                                    cwd=tmp, env=env, stdout=log, stderr=log)
            try:
                wait_ready(proc, base)
                headers = {"User-Agent": AGENT, "x-opencode-session": AFFINITY,
                           "x-opencode-client": "synthetic-test", "x-session-affinity": "ignored",
                           "Cookie": "synthetic-only", "x-untrusted-test": "must-not-forward"}
                first = body(ALIAS, BASE)
                status, response = request(base, first, headers)
                assert status == 200, status
                assert len(mock.captured) == 1
                verify_wire(mock.captured[-1], first, AFFINITY)
                answer = json.loads(response)
                assert answer["choices"][0]["message"]["tool_calls"][0]["id"] == CALL["id"]
                assert answer["usage"]["prompt_tokens_details"]["cached_tokens"] == 1920
                follow = BASE + [{"role": "assistant", "content": None, "tool_calls": [CALL]},
                                 {"role": "tool", "tool_call_id": CALL["id"], "content": "alpha"}]
                second = body(ALIAS, follow, True)
                status, response = request(base, second, dict(headers,
                    **{"x-opencode-session-id": "synthetic-child", "x-opencode-parent-session-id": "parent"}))
                assert status == 200, status
                assert len(mock.captured) == 2
                verify_wire(mock.captured[-1], second, AFFINITY)
                assert mock.captured[1][2]["messages"][:len(BASE)] == mock.captured[0][2]["messages"]
                usage_events = [json.loads(line[6:]) for line in response.splitlines()
                                if line.startswith("data: {")]
                assert any((e.get("usage") or {}).get("prompt_tokens_details", {}).get("cached_tokens") == 1920
                           for e in usage_events), "Streaming cache usage missing"
                # Verify the native direct request baseline reaches the same mock
                # with the same cache-relevant fields, excluding the public alias.
                status, _ = request(upstream, body(MODEL, follow, True),
                                    headers, UPSTREAM_KEY)
                assert status == 200 and len(mock.captured) == 3
                direct = mock.captured[-1][2]
                for field in ("messages", "tools", "reasoning_effort", "stream_options"):
                    assert direct[field] == mock.captured[1][2][field], "Direct parity: " + field
                for bad in ({"User-Agent": AGENT},
                            {"User-Agent": AGENT, "x-opencode-session": "invalid space"}):
                    status, _ = request(base, first, bad)
                    assert status == 400, status
                assert len(mock.captured) == 3, "Invalid request reached upstream"
                print("PASS: full proxy affinity, streaming usage, tool history, direct wire parity, rejection")
            except Exception:
                log.seek(0)
                print(log.read()[-6000:])  # isolated synthetic data only
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                mock.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
