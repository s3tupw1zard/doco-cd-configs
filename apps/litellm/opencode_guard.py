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
# Request fields with which LiteLLM 1.111.0 lets a client choose retry targets,
# at top level or inside router_settings_override (merged after this hook).
_FALLBACK_FIELDS = ("fallbacks", "context_window_fallbacks", "content_policy_fallbacks")


# A fallback entry is merged over the request on the retry, so these would
# replace the upstream credentials, endpoint or chat guard headers.
_FALLBACK_UPSTREAM_FIELDS = (
    "api_key", "api_base", "base_url", "extra_headers", "headers", "provider_specific_header",
)
# custom_llm_provider keeps the deployment's server-side key but sends it to that
# provider's endpoint. It is refused for every model.
_PROVIDER_FIELD = "custom_llm_provider"


def _proxy_sets_provider(call_type):
    # LiteLLM 1.111.0 writes custom_llm_provider itself on these routes, before
    # this hook runs, often as a default the client never sent.
    name = str(call_type)
    return name.startswith("avideo_") or "_skill" in name or "container" in name


# A client must not switch off message redaction. LiteLLM 1.111.0 drops this
# header itself unless a key or team sets allow_client_message_redaction_opt_out.
_REDACTION_OPT_OUT_HEADER = "litellm-disable-message-redaction"


def _strip_redaction_opt_out(data):
    # Redaction reads metadata.headers. Change the dicts in place: LiteLLM's
    # logging object can already hold references to them.
    for name in ("metadata", "litellm_metadata", "proxy_server_request"):
        container = data.get(name)
        headers = container.get("headers") if isinstance(container, dict) else None
        if isinstance(headers, dict):
            for key in [k for k in headers if str(k).lower() == _REDACTION_OPT_OUT_HEADER]:
                del headers[key]


def _named_models(model):
    # The proxy accepts "a,b" (and authorises each list entry) and fans a chat
    # request out to every name, so each part has to be checked on its own.
    values = model if isinstance(model, (list, tuple)) else (model,)
    return [part.strip() for value in values for part in str(value).split(",")]


def _tool_models(value):
    """Yield only the "model" field of tool entries.

    A tool name or a property of its parameter schema is request content and
    can look exactly like a model alias, so nothing else inside tools is a
    routing target.
    """
    entries = value if isinstance(value, (list, tuple)) else (value,)
    for entry in entries:
        if isinstance(entry, dict) and "model" in entry:
            yield from _fallback_targets(entry["model"])


def _fallback_targets(value):
    """Yield the model names a client fallback value can route to.

    Entries are a name, {"model": name, ...} or {source: [targets]}, and may
    nest further fallbacks.
    """
    if isinstance(value, str):
        yield from _named_models(value)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _fallback_targets(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            # Tools are request content: only their own "model" field counts.
            if key == "tools":
                yield from _tool_models(item)
            # Next to "model", only lists can still name targets; messages and
            # input are request content, as are plain override values.
            elif key == "model" or (key not in ("messages", "input")
                                    and ("model" not in value or isinstance(item, list))):
                yield from _fallback_targets(item)


def _client_fallback_targets(data):
    for source in (data, data.get("router_settings_override")):
        if isinstance(source, dict):
            for field in _FALLBACK_FIELDS:
                yield from _fallback_targets(source.get(field))


def _fallback_upstream_field(value, fields):
    """Return the first of fields set by an entry of a fallback value."""
    if isinstance(value, dict):
        for field in fields:
            if field in value:
                return field
        # An entry with "model" nests only through further fallback settings.
        # Otherwise it can be {source: [targets]}. Messages, input and tools are
        # request content with keys of their own.
        nested = (*_FALLBACK_FIELDS, "router_settings_override")
        value = [item for key, item in value.items()
                 if key in nested
                 or ("model" not in value and key not in ("messages", "input", "tools"))]
    if isinstance(value, (list, tuple)):
        for item in value:
            field = _fallback_upstream_field(item, fields)
            if field:
                return field
    return None


def _client_fallback_upstream_field(data, fields):
    for source in (data, data.get("router_settings_override")):
        if isinstance(source, dict):
            for name in _FALLBACK_FIELDS:
                field = _fallback_upstream_field(source.get(name), fields)
                if field:
                    return field
    return None


def _is_go(names):
    return any(name.startswith(("go-", "opencode_go/")) for name in names)


def _drop_client_fallbacks(data):
    for field in _FALLBACK_FIELDS:
        data.pop(field, None)
    override = data.get("router_settings_override")
    if isinstance(override, dict):
        # Copy: the object can be the key's or team's saved settings.
        data["router_settings_override"] = {
            k: v for k, v in override.items() if k not in _FALLBACK_FIELDS}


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
        _strip_redaction_opt_out(data)
        # Every model, not only Go. Without a model no deployment key can be
        # picked, which is the only case left open for the routes above.
        if data.get(_PROVIDER_FIELD) is not None and (
            data.get("model") or not _proxy_sets_provider(call_type)
        ):
            raise HTTPException(400, "Client requests must not set " + _PROVIDER_FIELD)
        if _client_fallback_upstream_field(data, (_PROVIDER_FIELD,)):
            raise HTTPException(400, "Client fallbacks must not set " + _PROVIDER_FIELD)
        requested = data.get("model", "")
        # An auxiliary alias is only valid as the single, exact model name.
        if not (isinstance(requested, str) and requested in _AUXILIARY_MODELS) and any(
            name in _AUXILIARY_MODELS for name in _named_models(requested)
        ):
            raise HTTPException(400, _WRONG_ENDPOINT)
        # A retry would send this request's traffic to the target without
        # running this hook again, whatever the primary model is.
        targets = list(_client_fallback_targets(data))
        if any(name in _AUXILIARY_MODELS for name in targets):
            raise HTTPException(400, _WRONG_ENDPOINT)
        # A comma or JSON list can name several models: one Go name makes the
        # request Go traffic. Auxiliary aliases only get here as the exact string.
        names = _named_models(requested)
        model = requested if isinstance(requested, str) else ""
        # Go chat traffic, as primary or as retry target. Auxiliary requests
        # lose all client fallbacks below instead.
        if model not in _AUXILIARY_MODELS and (_is_go(names) or _is_go(targets)):
            field = _client_fallback_upstream_field(data, _FALLBACK_UPSTREAM_FIELDS)
            if field:
                raise HTTPException(400, "Client fallbacks must not set " + field)
        if not _is_go(names):
            return data
        if model in _AUXILIARY_MODELS:
            if call_type not in _AUXILIARY_MODELS[model]:
                raise HTTPException(400, _WRONG_ENDPOINT)
            # Do not forward arbitrary caller-supplied upstream headers or
            # credentials, even for calls without a session.
            for field in _CALLER_UPSTREAM_FIELDS:
                data.pop(field, None)
            # A fallback entry can set those fields again on the retry.
            _drop_client_fallbacks(data)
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
