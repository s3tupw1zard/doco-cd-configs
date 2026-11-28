"""Forward only authentic, caller-supplied affinity and identification headers."""
import re

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger


# The auxiliary APIs explicitly do not require conversation affinity. Each alias
# serves only its own API: the value lists the call_type strings which LiteLLM
# 1.111.0 passes to this hook (/v1/embeddings, /v1/decisions, /v1/systemone).
_EMBEDDING_CALLS = frozenset({"aembedding"})
_DECISION_CALLS = frozenset({"adecisions", "asystemone"})
_AUXILIARY_MODELS = {
    "go-qwen3-embedding-8b": _EMBEDDING_CALLS,
    "go-text-embedding-3-small": _EMBEDDING_CALLS,
    "go-jev-1.14": _DECISION_CALLS,
}
# Request fields which would let a caller choose upstream credentials, headers
# or body content.
_CALLER_UPSTREAM_FIELDS = ("api_key", "headers", "extra_body", "provider_specific_header")
# Go requires an own User-Agent instead of a generic SDK name.
_AUXILIARY_USER_AGENT = "litellm-auxiliary/1.0"


_WRONG_ENDPOINT = "This model does not serve this endpoint"


def _named_models(model):
    # The proxy accepts "a,b" (and authorises each list entry) and fans a chat
    # request out to every name, so each part has to be checked on its own.
    values = model if isinstance(model, (list, tuple)) else (model,)
    return [part.strip() for value in values for part in str(value).split(",")]


def _session_header(headers):
    # OpenCode's affinity can intentionally be shared by related sessions.
    # An explicitly supplied LiteLLM conversation header is a fallback,
    # not a generated request/trace ID or the child session's own ID.
    for name in ("x-opencode-session", "x-session-affinity", "x-litellm-session-id"):
        if name in headers:
            return headers[name]
    return ""


class OpenCodeGuard(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        requested = data.get("model", "")
        # An auxiliary alias is only valid as the single, exact model name.
        if not (isinstance(requested, str) and requested in _AUXILIARY_MODELS) and any(
            name in _AUXILIARY_MODELS for name in _named_models(requested)
        ):
            raise HTTPException(400, _WRONG_ENDPOINT)
        model = str(requested)
        if not model.startswith(("go-", "opencode_go/")):
            return data
        if model in _AUXILIARY_MODELS:
            if call_type not in _AUXILIARY_MODELS[model]:
                raise HTTPException(400, _WRONG_ENDPOINT)
            # Do not forward arbitrary caller-supplied upstream headers or
            # credentials, even for calls without a session.
            for field in _CALLER_UPSTREAM_FIELDS:
                data.pop(field, None)
            data["extra_headers"] = {"User-Agent": _AUXILIARY_USER_AGENT}
            return data
        request = data.get("proxy_server_request") or {}
        headers = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
        agent = headers.get("user-agent", "")
        session = _session_header(headers)
        if not agent.strip() or len(agent) > 512 or not re.fullmatch(r"[ -~]+", agent):
            raise HTTPException(400, "A valid client User-Agent is required")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", session):
            raise HTTPException(400, "A stable caller session header is required")
        # Do not forward client Authorization, cookies, project metadata, or
        # arbitrary extra_headers. LiteLLM inserts the real upstream API key.
        upstream = {"User-Agent": agent, "x-opencode-session": session}
        client = headers.get("x-opencode-client")
        if client and len(client) <= 128 and re.fullmatch(r"[ -~]+", client):
            upstream["x-opencode-client"] = client
        data["extra_headers"] = upstream
        return data


proxy_handler_instance = OpenCodeGuard()
