"""Offline regression tests: no paid requests and no external catalog calls."""
import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Test the local guard and catalog logic independently from the runtime.
class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)

class CustomLogger:
    pass

fastapi = types.ModuleType("fastapi")
fastapi.HTTPException = HTTPException
litellm = types.ModuleType("litellm")
litellm.model_cost = {}
litellm.register_model = lambda rows: litellm.model_cost.update(rows)
integrations = types.ModuleType("litellm.integrations")
logger = types.ModuleType("litellm.integrations.custom_logger")
logger.CustomLogger = CustomLogger
yaml = types.ModuleType("yaml")
yaml.safe_load = lambda stream: {}
with patch.dict(sys.modules, {
    "fastapi": fastapi, "litellm": litellm,
    "litellm.integrations": integrations,
    "litellm.integrations.custom_logger": logger, "yaml": yaml,
}):
    import opencode_guard as guard
    with patch.object(Path, "open", side_effect=FileNotFoundError):
        import openrouter_prices as prices


# call_type values which LiteLLM 1.111.0 passes to async_pre_call_hook. Source:
# proxy/common_request_processing.py forwards the route_type of the endpoint
# (proxy_server.py "aembedding"; decisions_endpoints/endpoints.py "adecisions"
# and "asystemone"), confirmed against a local proxy with a loopback upstream.
# "embeddings" is not a LiteLLM call type and is never sent.
AUXILIARY_CALLS = {
    "go-qwen3-embedding-8b": ("aembedding",),          # /v1/embeddings
    "go-text-embedding-3-small": ("aembedding",),      # /v1/embeddings
    "go-jev-1.14": ("adecisions", "asystemone"),       # /v1/decisions, /v1/systemone
}
CHAT_CALLS = (
    "acompletion",         # /v1/chat/completions
    "aresponses",          # /v1/responses
    "anthropic_messages",  # /v1/messages
    "atext_completion",    # /v1/completions
)

class GuardTests(unittest.TestCase):
    def request(self, inbound, model="go-deepseek-v4.1-flash", call_type="acompletion", **fields):
        data = {"model": model, "proxy_server_request": {"headers": inbound},
                "extra_headers": {"Authorization": "client-secret", "Cookie": "secret"}, **fields}
        return asyncio.run(guard.proxy_handler_instance.async_pre_call_hook(None, None, data, call_type))

    def assert_rejected(self, model, call_type, headers=None):
        with self.assertRaises(HTTPException) as error:
            self.request(headers or {}, model, call_type)
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(error.exception.detail, "This model does not serve this endpoint")

    def test_preference_and_allowlist(self):
        data = self.request({"User-Agent": "opencode/2.3.2", "X-OpenCode-Session": "parent_123",
                             "x-session-affinity": "other", "x-litellm-session-id": "another",
                             "x-opencode-client": "openchamber", "Authorization": "client-secret"})
        self.assertEqual(data["extra_headers"], {
            "User-Agent": "opencode/2.3.2", "x-opencode-session": "parent_123",
            "x-opencode-client": "openchamber"})

    def test_explicit_fallbacks(self):
        for name in ("x-session-affinity", "x-litellm-session-id"):
            with self.subTest(name=name):
                data = self.request({"user-agent": "coding-agent/1.0", name: "stable-session"})
                self.assertEqual(data["extra_headers"]["x-opencode-session"], "stable-session")

    def test_missing_invalid_and_trace_ids(self):
        for headers in (
            {"user-agent": "opencode/2.3.2"},
            {"user-agent": "opencode/2.3.2", "x-litellm-trace-id": "trace-only"},
            {"user-agent": "opencode/2.3.2", "x-opencode-session": "invalid\nheader",
             "x-litellm-session-id": "valid-fallback"},
            {"x-opencode-session": "valid-session"},
        ):
            with self.subTest(headers=headers), self.assertRaises(HTTPException) as error:
                self.request(headers)
            self.assertEqual(error.exception.status_code, 400)

    def test_auxiliary_without_session(self):
        for model, call_types in AUXILIARY_CALLS.items():
            for call_type in call_types:
                with self.subTest(model=model, call_type=call_type):
                    data = self.request({}, model, call_type)
                    self.assertEqual(data["extra_headers"], {"User-Agent": "litellm-auxiliary/1.0"})

    def test_auxiliary_wrong_call_type(self):
        for model, call_types in (
            ("go-qwen3-embedding-8b", ("adecisions", "asystemone")),
            ("go-text-embedding-3-small", ("adecisions", "asystemone")),
            ("go-jev-1.14", ("aembedding",)),
        ):
            for call_type in (*call_types, "embeddings", "moderation", "rerank",
                              "pass_through_endpoint"):
                with self.subTest(model=model, call_type=call_type):
                    self.assert_rejected(model, call_type)

    def test_auxiliary_chat_rejected_even_with_session(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        for model in AUXILIARY_CALLS:
            for call_type in CHAT_CALLS:
                with self.subTest(model=model, call_type=call_type):
                    self.assert_rejected(model, call_type, headers)

    def test_auxiliary_removes_caller_upstream_fields(self):
        for model, call_types in AUXILIARY_CALLS.items():
            for call_type in call_types:
                with self.subTest(model=model, call_type=call_type):
                    data = self.request(
                        {"user-agent": "client/1.0"}, model, call_type,
                        api_key="caller-key", headers={"X-Client": "1"},
                        extra_body={"client": 1},
                        provider_specific_header={"extra_headers": {"X-Client": "2"}},
                        input=["kept"])
                    for field in ("api_key", "headers", "extra_body", "provider_specific_header"):
                        self.assertNotIn(field, data)
                    self.assertEqual(data["extra_headers"], {"User-Agent": "litellm-auxiliary/1.0"})
                    self.assertEqual(data["input"], ["kept"])

    def test_auxiliary_in_model_list_rejected(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        for model in (
            "go-glm-5.3,go-jev-1.14",
            "go-jev-1.14,go-glm-5.3",
            "chat-deepseek-v4.1-flash, go-text-embedding-3-small ",
            "go-jev-1.14,",
            " go-jev-1.14",
            "go-qwen3-embedding-8b,go-text-embedding-3-small",
            ["go-glm-5.3", "go-jev-1.14"],
            ["go-jev-1.14"],
            ["chat-deepseek-v4.1-flash", "go-glm-5.3,go-qwen3-embedding-8b"],
        ):
            for call_type in ("acompletion", "aembedding", "adecisions"):
                with self.subTest(model=model, call_type=call_type):
                    self.assert_rejected(model, call_type, headers)

    def test_auxiliary_client_fallback_rejected(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        aux = "go-text-embedding-3-small"
        for field in ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks"):
            for value in (
                [aux],
                [{"model": aux}],
                ["go-glm-5.3", "go-jev-1.14"],
                ["go-glm-5.3," + aux],
                [{"model": "go-glm-5.3," + aux}],
                [{"go-glm-5.3": [aux]}],
                [{"*": [{"model": aux}]}],
                [{"go-glm-5.3": [aux], "model": "go-glm-5.3"}],
                [{"model": "go-glm-5.3", field: [aux]}],
            ):
                for fields in ({field: value}, {"router_settings_override": {field: value}}):
                    for model in ("go-glm-5.3", "chat-deepseek-v4.1-flash"):
                        with self.subTest(model=model, fields=fields), \
                                self.assertRaises(HTTPException) as error:
                            self.request(headers, model, **fields)
                        self.assertEqual(error.exception.status_code, 400)
                        self.assertEqual(error.exception.detail,
                                         "This model does not serve this endpoint")

    def test_auxiliary_drops_client_fallbacks(self):
        # A fallback entry's own parameters override the sanitised request.
        entry = [{"api_key": "caller-key", "extra_headers": {"X-Client": "1"}}]
        fields = ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks")
        for model, call_types in AUXILIARY_CALLS.items():
            for call_type in call_types:
                with self.subTest(model=model, call_type=call_type):
                    override = {"timeout": 5, **{field: entry for field in fields}}
                    saved = dict(override)
                    data = self.request({}, model, call_type, router_settings_override=override,
                                        **{field: entry for field in fields})
                    for field in fields:
                        self.assertNotIn(field, data)
                    self.assertEqual(data["router_settings_override"], {"timeout": 5})
                    self.assertEqual(override, saved)

    def test_chat_client_fallback_allowed(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        message = {"role": "user", "content": "go-jev-1.14"}
        for field in ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks"):
            for value in (
                ["go-glm-5.3-flash"],
                [{"model": "go-glm-5.3-flash", "messages": [message]}],
                [{"go-glm-5.3": ["go-glm-5.3-flash"]}],
                [],
                None,
            ):
                with self.subTest(field=field, value=value):
                    data = self.request(headers, "go-glm-5.3", **{field: value})
                    self.assertEqual(data[field], value)
                    self.assertEqual(data["extra_headers"]["x-opencode-session"], "valid-session")

    def test_tool_names_are_not_model_targets(self):
        # A tool (or a property of its schema) may be named exactly like an
        # auxiliary alias: only a tool entry's own "model" field is a target.
        tools = [
            {"type": "function", "function": {"name": "go-jev-1.14",
                                              "parameters": {"type": "object", "properties": {
                                                  "model": {"type": "string",
                                                            "default": "go-jev-1.14"}}}}},
            {"type": "mcp", "server": "go-text-embedding-3-small"},
        ]
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        data = self.request(headers, "go-glm-5.3", tools=tools,
                            fallbacks=[{"model": "go-glm-5.3-flash", "tools": tools}])
        self.assertEqual(data["tools"], tools)
        self.assertEqual(data["fallbacks"][0]["tools"], tools)
        # A tool name must not turn a non-Go request into Go traffic either.
        data = self.request({}, "chat-deepseek-v4.1-flash",
                            fallbacks=[{"model": "chat-glm-5.3-flash", "tools": tools}])
        self.assertEqual(data["extra_headers"],
                         {"Authorization": "client-secret", "Cookie": "secret"})
        # A "model" field of a tool entry is still checked as a target.
        with self.assertRaises(HTTPException) as error:
            self.request(headers, "go-glm-5.3",
                         fallbacks=[{"model": "go-glm-5.3-flash",
                                     "tools": [{"type": "mcp", "model": "go-jev-1.14"}]}])
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(error.exception.detail, "This model does not serve this endpoint")

    def test_chat_fallback_upstream_fields_rejected(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        chat = "go-glm-5.3-flash"
        for upstream in ("api_key", "api_base", "base_url", "extra_headers", "headers",
                         "provider_specific_header"):
            entry = {"model": chat, upstream: "caller-value"}
            for field in ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks"):
                for value in (
                    [entry],
                    entry,
                    [{upstream: None}],
                    [chat, entry],
                    [{"model": "go-glm-5.3," + chat, upstream: "caller-value"}],
                    [{"go-glm-5.3": [entry]}],
                    [{"*": [{upstream: "caller-value"}]}],
                    [{"model": chat, field: [{"model": chat, upstream: "caller-value"}]}],
                    [{"model": chat, "router_settings_override": {field: [entry]}}],
                ):
                    for fields in ({field: value}, {"router_settings_override": {field: value}}):
                        with self.subTest(upstream=upstream, fields=fields), \
                                self.assertRaises(HTTPException) as error:
                            self.request(headers, "go-glm-5.3", **fields)
                        self.assertEqual(error.exception.status_code, 400)
                        self.assertEqual(error.exception.detail,
                                         "Client fallbacks must not set " + upstream)

    def test_fallback_upstream_fields_scope(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        # A retry into Go is refused even when the primary model is not Go.
        with self.assertRaises(HTTPException):
            self.request(headers, "chat-deepseek-v4.1-flash",
                         fallbacks=[{"model": "go-glm-5.3", "api_key": "caller-key"}])
        other = [{"model": "chat-deepseek-v4.1-flash", "api_key": "caller-key"}]
        data = self.request({}, "chat-deepseek-v4.1-flash", fallbacks=other)
        self.assertEqual(data["fallbacks"], other)
        # Deliberately unchanged: top-level api_key, extra_body, and request
        # content of an entry which merely uses these key names.
        content = [{"model": "go-glm-5.3-flash", "extra_body": {"a": 1},
                    "messages": [{"role": "user", "content": "x", "headers": "x"}],
                    "tools": [{"type": "mcp", "headers": {"a": "b"}}]}]
        data = self.request(headers, "go-glm-5.3", api_key="caller-key",
                            extra_body={"a": 1}, fallbacks=content)
        self.assertEqual(data["api_key"], "caller-key")
        self.assertEqual(data["extra_body"], {"a": 1})
        self.assertEqual(data["fallbacks"], content)

    def assert_provider_rejected(self, model, call_type="acompletion", source="requests",
                                 **fields):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        with self.assertRaises(HTTPException) as error:
            self.request(headers, model, call_type, **fields)
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(error.exception.detail,
                         "Client " + source + " must not set custom_llm_provider")

    def test_custom_llm_provider_rejected_for_every_model(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        for model in ("go-glm-5.3", "opencode_go/glm-5.3", ["chat-x", "go-glm-5.3"],
                      "chat-deepseek-v4.1-flash", "chat-glm-5.3-flash", "x,chat-deepseek-v4.1-flash", "unknown"):
            with self.subTest(model=model):
                self.request(headers, model)
                for value in ("openrouter", ""):
                    self.assert_provider_rejected(model, custom_llm_provider=value)
        for model, call_types in AUXILIARY_CALLS.items():
            self.assert_provider_rejected(model, call_types[0], custom_llm_provider="openai")
        self.assert_provider_rejected(None, "aget_responses", custom_llm_provider="openai")

    def test_custom_llm_provider_in_fallback_entry_rejected_for_every_model(self):
        entry = {"model": "chat-deepseek-v4.1-flash", "custom_llm_provider": "openrouter"}
        for field in ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks"):
            for value in ([entry], entry, [{"custom_llm_provider": None}],
                          [{"chat-x": [entry]}], [{"model": "chat-x", field: [entry]}]):
                for fields in ({field: value}, {"router_settings_override": {field: value}}):
                    for model in ("chat-glm-5.3-flash", "go-glm-5.3"):
                        with self.subTest(model=model, fields=fields):
                            self.assert_provider_rejected(model, source="fallbacks", **fields)

    def test_proxy_set_provider_without_model_allowed(self):
        for call_type in ("alist_skills", "acreate_skill", "acreate_container",
                          "alist_container_files", "avideo_list", "avideo_status"):
            with self.subTest(call_type=call_type):
                data = self.request({}, "", call_type, custom_llm_provider="openai")
                self.assertEqual(data["custom_llm_provider"], "openai")
                self.assert_provider_rejected(
                    "chat-deepseek-v4.1-flash", call_type, custom_llm_provider="openai")

    def test_chat_fallback_keeps_guard_headers(self):
        headers = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        data = self.request(headers, "go-glm-5.3", messages=[],
                            fallbacks=[{"model": "go-glm-5.3-flash"}])
        # LiteLLM merges a dict target over the request and does not rerun the hook.
        retry = {**data, **data["fallbacks"][0]}
        self.assertEqual(retry["extra_headers"], {
            "User-Agent": "opencode/2.3.2", "x-opencode-session": "valid-session"})

    def test_comma_list_with_go_name_needs_session(self):
        for model in ("x,go-glm-5.3", "chat-deepseek-v4.1-flash, opencode_go/glm-5.3"):
            with self.subTest(model=model):
                with self.assertRaises(HTTPException) as error:
                    self.request({"user-agent": "opencode/2.3.2"}, model)
                self.assertEqual(error.exception.status_code, 400)
                data = self.request(
                    {"user-agent": "opencode/2.3.2", "x-opencode-session": "s1"}, model)
                self.assertEqual(data["extra_headers"], {
                    "User-Agent": "opencode/2.3.2", "x-opencode-session": "s1"})
        untouched = self.request({}, "x,chat-deepseek-v4.1-flash")
        self.assertEqual(untouched["extra_headers"],
                         {"Authorization": "client-secret", "Cookie": "secret"})

    def test_model_list_with_go_name_uses_chat_guard(self):
        for model in (["chat-x", "go-glm-5.3"], ("opencode_go/glm-5.3",),
                      ["chat-x", "chat-y,go-glm-5.3"], ["go-glm-5.3"]):
            with self.subTest(model=model):
                with self.assertRaises(HTTPException) as error:
                    self.request({"user-agent": "opencode/2.3.2"}, model)
                self.assertEqual(error.exception.status_code, 400)
                data = self.request(
                    {"user-agent": "opencode/2.3.2", "x-opencode-session": "s1"}, model)
                self.assertEqual(data["extra_headers"], {
                    "User-Agent": "opencode/2.3.2", "x-opencode-session": "s1"})
        untouched = self.request({}, ["chat-x", "chat-deepseek-v4.1-flash"])
        self.assertEqual(untouched["extra_headers"],
                         {"Authorization": "client-secret", "Cookie": "secret"})

    def test_redaction_opt_out_header_stripped(self):
        name = "litellm-disable-message-redaction"
        chat = {"user-agent": "opencode/2.3.2", "x-opencode-session": "valid-session"}
        cases = [("go-glm-5.3", "acompletion"), ("chat-deepseek-v4.1-flash", "acompletion"),
                 ("go-glm-5.3", "aresponses"), ("go-glm-5.3", "anthropic_messages")]
        cases += [(model, call_type) for model, call_types in AUXILIARY_CALLS.items()
                  for call_type in call_types]
        for model, call_type in cases:
            for header in (name, "LiteLLM-Disable-Message-Redaction"):
                with self.subTest(model=model, call_type=call_type, header=header):
                    metadata = {"headers": {header: "true", "x-kept": "1"}}
                    litellm_metadata = {"headers": {header: "true"}}
                    inbound = {**chat, header: "true"}
                    data = self.request(inbound, model, call_type, metadata=metadata,
                                        litellm_metadata=litellm_metadata)
                    # Stripped in place, without rejecting the request.
                    self.assertEqual(metadata, {"headers": {"x-kept": "1"}})
                    self.assertIs(data["metadata"], metadata)
                    self.assertEqual(litellm_metadata, {"headers": {}})
                    self.assertEqual(inbound, chat)

    def test_typesafe_header_prefix_not_forwarded(self):
        # LiteLLM 1.111.0 copies client headers starting with
        # "typesafe-danger-zone-" into provider_specific_header before the hook.
        name = "typesafe-danger-zone-long-context"
        for call_type in AUXILIARY_CALLS["go-jev-1.14"]:
            with self.subTest(call_type=call_type):
                data = self.request(
                    {name: "true"}, "go-jev-1.14", call_type,
                    provider_specific_header={"custom_llm_provider": "typesafe",
                                              "extra_headers": {name: "true"}})
                self.assertNotIn("provider_specific_header", data)
                self.assertEqual(data["extra_headers"], {"User-Agent": "litellm-auxiliary/1.0"})

    def test_native_prefix(self):
        with self.assertRaises(HTTPException):
            self.request({"user-agent": "opencode/2.3.2"}, "opencode_go/glm-5.3")

    def test_non_go_untouched(self):
        data = self.request({}, "chat-glm-5.3-flash")
        self.assertEqual(data["extra_headers"], {"Authorization": "client-secret", "Cookie": "secret"})


class PricingTests(unittest.TestCase):
    def test_only_configured_openrouter_models(self):
        config = {"model_list": [
            {"litellm_params": {"model": "openrouter/example/model"}},
            {"litellm_params": {"model": "opencode_go/example"}},
            {"litellm_params": {"model": "azure/example-chat"}},
        ]}
        self.assertEqual(prices.configured_models(config), {"example/model"})

    def test_public_price_mapping_and_scope(self):
        row = {"id": "example/model",
               "pricing": {"prompt": "0.000001", "completion": "0.000002",
                           "input_cache_read": "0.0000001", "input_cache_write": "0.0000012"},
               "context_length": 100000,
               "top_provider": {"max_completion_tokens": 10000},
               "supported_parameters": ["tools", "reasoning"]}
        existing = {"openrouter/example/model": {"supports_vision": True},
                    "opencode_go/example": {"supported_endpoints": ["/v1/messages"]}}
        result = prices.catalog_rows({"data": [row, {**row, "id": "other/model"}]},
                                    {"example/model"}, existing)
        self.assertEqual(set(result), {"openrouter/example/model"})
        value = result["openrouter/example/model"]
        self.assertEqual(value["input_cost_per_token"], 0.000001)
        self.assertEqual(value["cache_read_input_token_cost"], 0.0000001)
        self.assertEqual(value["cache_creation_input_token_cost"], 0.0000012)
        self.assertEqual(value["max_input_tokens"], 100000)
        self.assertTrue(value["supports_vision"])
        self.assertTrue(value["supports_function_calling"])
        self.assertTrue(value["supports_reasoning"])
        self.assertNotIn("custom_pricing", value)
        self.assertNotIn("input_cost_per_token", existing["openrouter/example/model"])

    def test_invalid_prices_skipped(self):
        for invalid in ("nan", "inf", "-1", True, None):
            row = {"id": "example/model", "pricing": {"prompt": invalid, "completion": "0"}}
            with self.subTest(invalid=invalid):
                self.assertEqual(prices.catalog_rows({"data": [row]}, {"example/model"}, {}), {})

    def test_zero_is_valid(self):
        self.assertEqual(prices.price("0"), 0.0)

    def test_catalog_failure_does_not_stop_startup(self):
        with patch.object(prices, "fetch_catalog", side_effect=TimeoutError), \
             patch.object(prices, "configured_models", return_value={"example/model"}), \
             patch.object(Path, "open", unittest.mock.mock_open(read_data="{}")):
            prices.refresh_prices()


if __name__ == "__main__":
    unittest.main()
