"""OpenRouter transport with explicit model selection and endpoint failover."""
import json
import asyncio
import math
import os
import re
import time
from uuid import uuid4

import httpx
from fastapi import HTTPException
from langsmith import traceable

from .. import db
from ..brand import PRODUCT
from ..config import settings
from ..security import decrypt_secret_set
from ..tracing import sanitize
from . import caching
from .capabilities import validate_qualification
from .cooldown import with_cooldown

_catalog: tuple[float, list] = (0, [])
NEMOTRON = "nvidia/nemotron-3-ultra-550b-a55b:free"
DEFAULT_MAX_COMPLETION_TOKENS = 24576
# Leave enough headroom for persistence and checkpoint cleanup before the
# hosted Workflow invocation hard limit (currently 300 seconds).  The model
# may still use its advertised completion-token maximum; this is only the
# transport deadline for a single provider request.
DEFAULT_REQUEST_TIMEOUT_SECONDS = 240
# A few OpenRouter endpoints advertise tool support but reject the strict
# ``required`` selector at routing time.  Let them choose a tool call while
# still sending the full tool schema; connection tests and the graph validate
# the returned call before executing anything.
AUTO_TOOL_CHOICE_PREFIXES = ("meta/muse-spark-", "minimax/minimax-")


def _recover_text_tool_call(content, tools):
    """Recover a JSON tool-shaped answer from providers that omit tool_calls."""
    if not isinstance(content, str) or not content.strip():
        return None
    allowed = {item.get("function", {}).get("name") for item in tools
               if isinstance(item, dict) and isinstance(item.get("function"), dict)}
    if not allowed:
        return None
    try:
        value = json.loads(content)
    except (TypeError, ValueError, json.JSONDecodeError):
        # Some compatible endpoints return a complete inner tool list but
        # omit only the final bracket of the outer list: [[{...}]. Repair
        # that one framing character, then keep the normal allowlist and
        # Pydantic tool validation before any action can run.
        if not re.match(r"^\s*\[\s*\[", content) or not content.rstrip().endswith("]"):
            return None
        try:
            value = json.loads(content + "]")
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
        value = value[0]
    if not isinstance(value, list) or not value or not isinstance(value[0], dict):
        return None
    item = value[0]
    name = item.get("name")
    arguments = item.get("parameters", item.get("arguments", item.get("input")))
    if name not in allowed or not isinstance(arguments, dict):
        return None
    call_id = "recovered-" + uuid4().hex
    return {"id": call_id, "name": name, "input": arguments,
        "tool_call": {"id": call_id, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}}


def _tool_protocol_retry_result(body):
    """Turn an unusable model action into a safe, repairable no-call response.

    The graph already has a bounded recovery path for a model response with no
    usable tool call. Raising ModelFailure here bypassed that path and paused a
    saved CAD run before the model could correct its output. Never retain the
    malformed payload: it can contain arbitrary provider output and is not
    executable evidence.
    """
    usage = body.get("usage") if isinstance(body, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    server_tool_use = usage.get("server_tool_use")
    server_tool_use = server_tool_use if isinstance(server_tool_use, dict) else {}
    return {"protocolRetry": True, "message": {"role": "assistant", "content":
            "The provider response did not contain a valid tool action. Retry with exactly one valid action from the supplied tool schema."},
        "calls": [], "inputTokens": usage.get("prompt_tokens", 0),
        "outputTokens": usage.get("completion_tokens", 0), "cost": usage.get("cost"),
        "webSearchRequests": server_tool_use.get("web_search_requests", 0)}


class ModelFailure(Exception):
    def __init__(self, category: str, message: str, diagnostic: str = "", status_code: int | None = None):
        self.category = category
        self.diagnostic = diagnostic
        self.status_code = status_code
        self.retry_after_seconds = 60
        super().__init__(message)


def select_config(rows: list[dict], role: str, testing=False):
    selected = next((x for x in rows if x["role"] == role), None)
    if testing:
        return selected
    if selected and selected["active"] and selected["tested_at"]:
        return selected
    default = next((x for x in rows if x["role"] == "coordinator"), None)
    return default if default and default["active"] and default["tested_at"] else None


async def configuration(role: str, testing=False):
    table = "model_config_candidates" if testing else "model_configs"
    row = select_config(await db.rest(table, params={"role": f"in.({role},coordinator)"}), role, testing)
    if not row:
        raise ModelFailure("configuration", f"No usable {role} connection. Test and activate the default or this specialist in Settings, then Continue.")
    if row.get("provider", "openrouter") == "openrouter" and not row.get("context_length"):
        try:
            entry = next((item for item in await catalog() if item["id"] == row["model_id"]), {})
            row = {**row, "context_length":entry.get("context_length")}
        except ModelFailure:
            pass
    keys = decrypt_secret_set(row["encrypted_key"], row["role"])
    return {"provider": row.get("provider", "openrouter"), "base_url": row.get("base_url"), **row,
            "api_key": keys[0], "api_key_fallbacks": keys[1:]}


async def catalog(refresh=False):
    global _catalog
    if not refresh and _catalog[0] > time.monotonic():
        return _catalog[1]
    response = await db.client().get("https://openrouter.ai/api/v1/models", timeout=10)
    if not response.is_success:
        raise ModelFailure("catalog", "The model catalog is unavailable. No model request was sent.")
    rows = [m for m in response.json().get("data", []) if isinstance(m.get("id"), str) and isinstance(m.get("pricing"), dict)]
    _catalog = (time.monotonic() + 60, rows)
    return rows


async def known_context(provider: str, base_url: str | None, model_id: str, key: str) -> int | None:
    """How much a directly connected model can read, when a public source or the provider says so."""
    from . import native
    from .openai_compatible import is_private_endpoint
    found = await native.context_length({"provider": provider, "base_url": base_url, "model_id": model_id, "api_key": key})
    if found or (base_url and is_private_endpoint(base_url)):
        return found  # the names of private models are never looked up outside
    try:
        rows = await catalog()  # one public list; the model name is compared here
    except (ModelFailure, httpx.HTTPError, ValueError):
        return None
    name = model_id.lower().rsplit("/", 1)[-1]
    sizes = [m.get("context_length") for m in rows if m["id"].lower().rsplit("/", 1)[-1] == name and m.get("context_length")]
    return min(sizes) if sizes else None


def free_tool_model(model):
    try:
        pricing = model["pricing"]
        return (model["id"].endswith(":free") and "tools" in model.get("supported_parameters", [])
                and {"prompt", "completion"} <= pricing.keys()
                and all(str(x).strip() and math.isfinite(float(x)) and float(x) == 0 for x in pricing.values()))
    except (ValueError, TypeError, KeyError):
        return False


def completion_settings(model: dict | None, requested: int | None = None,
                        configured_override: int | None = None) -> tuple[str, int]:
    """Choose a useful output budget bounded by the provider's advertised limit.

    OpenRouter reserves against ``max_tokens`` when checking account credit. Asking
    for a model's entire 64K/128K output window can therefore reject a request that
    would actually produce a much smaller CAD tool call. The application budget is
    configurable, while the catalog value remains a hard upper bound.
    """
    supported = set((model or {}).get("supported_parameters") or [])
    raw_limit = ((model or {}).get("top_provider") or {}).get("max_completion_tokens")
    try:
        advertised = int(raw_limit) if raw_limit is not None else 0
    except (TypeError, ValueError):
        advertised = 0
    if advertised <= 0:
        advertised = DEFAULT_MAX_COMPLETION_TOKENS
    configured = configured_override or os.getenv("OPENROUTER_MAX_OUTPUT_TOKENS", str(DEFAULT_MAX_COMPLETION_TOKENS))
    try:
        application_budget = max(16, int(configured))
    except (TypeError, ValueError):
        application_budget = DEFAULT_MAX_COMPLETION_TOKENS
    desired = application_budget if requested is None else max(16, int(requested))
    limit = min(advertised, desired)
    parameter = "max_completion_tokens" if "max_completion_tokens" in supported else "max_tokens"
    return parameter, limit


def thinking_level(model: dict | None, least: bool = False) -> str | None:
    """A lower thinking level for a model that thinks long by default. Such a model can use its whole
    answer for thinking and be cut off before the first edit. After that has happened, `least` makes it
    act on the thoughts it already has. None keeps the default of the model."""
    info = (model or {}).get("reasoning") or {}
    if least:
        return next((level for level in ("none", "minimal", "low") if level in (info.get("supported_efforts") or [])), None)
    if info.get("default_effort") not in ("high", "xhigh", "max"):
        return None
    return next((level for level in ("medium", "low") if level in (info.get("supported_efforts") or [])), None)


def tool_choice_setting(model_id: str, tools: list[dict]) -> str:
    """Use the strictest tool mode accepted by the selected model endpoint."""
    if not tools:
        return "none"
    if model_id.startswith(AUTO_TOOL_CHOICE_PREFIXES):
        return "auto"
    return "required"


def failure(status: int, body: str, *, secret: str = "") -> ModelFailure:
    diagnostic = sanitize(body[:8000], [secret] if secret else ())
    if status in (400, 413, 422) and any(term in body.lower() for term in (
        "context length", "context_length", "context window", "prompt is too long",
        "too many input tokens", "input token limit", "prompt token limit",
    )):
        return ModelFailure("context_overflow",
            f"The model rejected the prompt as larger than its context window. {PRODUCT} can retry with less dialogue while preserving the authoritative request.",
            diagnostic, status_code=status)
    if status >= 500 and any(word in body.lower() for word in ("overload", "capacity", "unavailable")):
        return ModelFailure("overloaded", "The selected model's provider is temporarily overloaded. Wait, then Continue, or select another connection in Settings.", diagnostic)
    if status in (401, 403):
        return ModelFailure("access", "The provider rejected access. Check the saved key and access to this model.", diagnostic, status_code=status)
    if status == 429:
        daily = any(x in body.lower() for x in ("daily", "per-day", "per day"))
        return ModelFailure("quota" if daily else "rate_limit", "The free-model daily quota is exhausted. Wait for reset before continuing." if daily else "The model is rate-limited. Wait before continuing.")
    if status == 404 and any(x in body.lower() for x in ("data policy", "data collection", "privacy")):
        return ModelFailure("privacy", "No endpoint meets the configured data-collection policy. Choose a compatible model.")
    return ModelFailure("provider", f"The provider rejected this request (HTTP {status}). Check model availability and tool support.", diagnostic)


def _trace_inputs(inputs: dict) -> dict:
    from ..tracing import sanitize
    return sanitize({k: v for k, v in inputs.items() if k != "api_key"})


@traceable(name="OpenRouter chat", run_type="llm", process_inputs=_trace_inputs)
async def _openrouter_chat(*, api_key: str, model_id: str, messages: list[dict], tools: list[dict],
                           token_parameter: str, output_tokens: int, provider: dict,
                           web_search: bool, max_searches: int, parallel_tool_calls: bool = False,
                           session: str | None = None, thinking: str | None = None):
    request_tools = list(tools)
    if web_search and max_searches > 0:
        request_tools.append({"type": "openrouter:web_search", "parameters": {
            "max_total_results": min(3, max_searches * 3), "search_context_size": "low"}})
    from .tool_history import normalized_tool_history

    try:
        replay_messages = normalized_tool_history(messages)
    except ValueError as exc:
        raise ModelFailure("tool_protocol", str(exc)) from exc
    payload = {"model": model_id, "messages": replay_messages, "tools": request_tools,
        "tool_choice": tool_choice_setting(model_id, tools), "provider": provider,
        token_parameter: output_tokens}
    if parallel_tool_calls:
        payload["parallel_tool_calls"] = False
    if thinking:
        payload["reasoning"] = {"effort": thinking}
    response = await db.client().post("https://openrouter.ai/api/v1/chat/completions",
        # The session keeps one chat at one provider, where its cache is.
        headers={"Authorization": f"Bearer {api_key}", **({"x-session-id": session} if session else {})},
        json=payload, timeout=240)
    return {"status": response.status_code,
            "body": (response.text if response.is_success else sanitize(response.text, [api_key])),
            'retry_after':response.headers.get('retry-after')}


async def _turn_openrouter(config: dict, messages: list[dict], tools: list[dict], *, max_tokens: int | None = None,
               web_search=False, max_searches=0, allow_fallback=True):
    cfg = settings()
    messages = caching.marked(config, messages)
    session = config.get("cache_session") if caching.enabled(config) else None
    model = None
    try:
        model = next((m for m in await catalog() if m["id"] == config["model_id"]), None)
    except (ModelFailure,ValueError):
        if cfg.free_only:
            raise
    if cfg.free_only:
        if not model or not free_tool_model(model):
            raise ModelFailure("free_only", "Testing is restricted to listed zero-price models with tool support.")
    token_parameter, output_tokens = completion_settings(model, max_tokens,
        config.get("max_output_tokens"))
    supports_parallel_parameter = "parallel_tool_calls" in set((model or {}).get("supported_parameters") or [])
    # The request contains one exact model ID, so provider fallback may select a
    # different compatible endpoint but cannot silently substitute another model.
    policy = {"allow_fallbacks": allow_fallback, "require_parameters": True,
              "data_collection": config.get("data_collection", "deny")}
    if cfg.free_only:
        policy["max_price"] = {k: 0 for k in ("prompt", "completion", "request", "image", "audio")}
    thinking = thinking_level(model, config.get("think_least", False))
    try:
        # Large CAD tool calls may legitimately take longer than a short chat
        # response. Keep the deadline below the hosted workflow-step ceiling.
        request_timeout = min(
            max(30, int(os.getenv("OPENROUTER_REQUEST_TIMEOUT_SECONDS", DEFAULT_REQUEST_TIMEOUT_SECONDS))),
            240,
        )
        async with asyncio.timeout(request_timeout):
            trace_metadata = {"ls_provider": "openrouter", "ls_model_name": config["model_id"],
                "max_output_tokens": output_tokens, "output_token_parameter": token_parameter}
            raw = await _openrouter_chat(api_key=config["api_key"], model_id=config["model_id"],
                messages=messages, tools=tools, token_parameter=token_parameter,
                output_tokens=output_tokens, provider=policy,
                web_search=web_search, max_searches=max_searches,
                parallel_tool_calls=supports_parallel_parameter, session=session, thinking=thinking,
                langsmith_extra={"metadata": trace_metadata})
            if raw["status"] == 402:
                # OpenRouter rejects a request when the reserved completion
                # window exceeds the remaining credit, even if the model would
                # have stopped much earlier. Retry the rejected request once
                # using the provider's stated affordable budget.
                match = re.search(r"can only afford (\d+)", raw.get("body", ""), re.IGNORECASE)
                affordable = int(match.group(1)) if match else 0
                retry_tokens = max(1024, int(affordable * 0.9)) if affordable else 0
                if retry_tokens and retry_tokens < output_tokens:
                    output_tokens = retry_tokens
                    trace_metadata = {**trace_metadata, "max_output_tokens": output_tokens,
                        "credit_adjusted": True}
                    raw = await _openrouter_chat(api_key=config["api_key"], model_id=config["model_id"],
                        messages=messages, tools=tools, token_parameter=token_parameter,
                        output_tokens=output_tokens, provider=policy,
                        web_search=web_search, max_searches=max_searches,
                        parallel_tool_calls=supports_parallel_parameter, session=session, thinking=thinking,
                        langsmith_extra={"metadata": trace_metadata})
    except (httpx.TimeoutException, TimeoutError):
        raise ModelFailure("timeout", "The model exceeded its response timeout. Its outcome is uncertain; Continue only when ready to retry.") from None
    except httpx.HTTPError:
        raise ModelFailure("connection", "The model connection was interrupted. Continue deliberately to retry.") from None
    if raw["status"] < 200 or raw["status"] >= 300:
        raise with_cooldown(failure(raw["status"], raw["body"], secret=config["api_key"]),raw)
    try:
        body = json.loads(raw["body"])
    except (TypeError, ValueError, json.JSONDecodeError):
        return _tool_protocol_retry_result(None)
    if body.get("error"):
        error = body["error"]
        raise failure(int(error.get("code", 500)), str(error.get("message", "")), secret=config["api_key"])
    try:
        message = body["choices"][0]["message"]
        # Preserve opaque protocol fields in private state; never expose them as engineering evidence.
        safe_message = {"role": "assistant", "content": message.get("content") or ""}
        for field in ("reasoning_content", "reasoning_details"):
            if message.get(field):
                safe_message[field] = message[field]
        calls = []
        if message.get("tool_calls"):
            safe_message["tool_calls"] = message["tool_calls"]
            for item in message["tool_calls"]:
                calls.append({"id": item["id"], "name": item["function"]["name"],
                              "input": json.loads(item["function"]["arguments"])})
        if not calls:
            recovered = _recover_text_tool_call(message.get("content"), tools)
            if recovered:
                safe_message["tool_calls"] = [recovered["tool_call"]]
                calls.append({"id": recovered["id"], "name": recovered["name"],
                              "input": recovered["input"]})
        usage = body.get("usage", {})
        from .provenance import response_provenance
        return {"provenance": response_provenance(config, body, output_tokens), "message": safe_message, "calls": calls, **caching.counts(usage), "cost": usage.get("cost"),
                "cut": body["choices"][0].get("finish_reason") == "length",
                "webSearchRequests": (usage.get("server_tool_use") or {}).get("web_search_requests", 0)}
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        return _tool_protocol_retry_result(body)


async def turn(config: dict, messages: list[dict], tools: list[dict], *, max_tokens: int | None = None,
               web_search=False, max_searches=0, allow_fallback=True):
    """Dispatch through the configured provider without leaking provider details into graph code."""
    from ..tools import provider_tools
    from .provenance import require_qualified_identity
    tools = provider_tools(config, tools)
    if config.get("provider", "openrouter") != "openrouter":
        if config["provider"] == "openai_compatible":
            from .openai_compatible import turn as direct_turn
        else:
            from .native import turn as direct_turn
        result = await direct_turn(config, messages, tools, max_tokens=max_tokens,
                                     web_search=web_search, max_searches=max_searches,
                                     allow_fallback=allow_fallback)
        return require_qualified_identity(config, result)
    result = await _turn_openrouter(config, messages, tools, max_tokens=max_tokens,
                                  web_search=web_search, max_searches=max_searches,
                                  allow_fallback=allow_fallback)
    return require_qualified_identity(config, result)


def retry_config(config: dict) -> dict:
    """Choose a provider-specific model for an explicit retry."""
    if config.get("provider", "openrouter") == "openai_compatible":
        from .openai_compatible import retry_config as compatible_retry_config
        return compatible_retry_config(config)
    return config


def reason_given(diagnostic: str) -> str:
    """The service's own words for a refusal, for the person who sets up the model."""
    try:
        error = json.loads(diagnostic)["error"]
        extra = error.get("metadata") or {}
        words = [error.get("message"), extra.get("raw"), *(extra.get("reasons") or [])]
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""
    return " ".join(dict.fromkeys(" ".join(w.split()) for w in words if isinstance(w, str)))[:400]


async def test_connection(role: str):
    candidate = await db.one('model_config_candidates', {'role': f'eq.{role}'}, required=False)
    # Retesting a working connection is read-only. Failed qualification of a
    # staged replacement must never disable the active configuration.
    config = await configuration(role, testing=bool(candidate))
    test_tool = [{"type": "function", "function": {"name": "connection_check", "description": "Check tool calling",
                  "parameters": {"type": "object", "properties": {"value": {"type": "string", "enum": ["ready"]}},
                                 "required": ["value"], "additionalProperties": False}}}]
    try:
        # A connection test must prove the selected model itself works. Do not
        # let a production fallback mark a rate-limited primary as tested.
        messages = [{"role":"user","content":"Call connection_check with value ready. Do not answer with text."}]
        receipts = []
        for _ in range(2):
            from ..agent_context import fit_context
            messages = fit_context(messages,test_tool,config,2048,lambda history:history)
            result = await turn(config,messages,test_tool,max_tokens=2048,allow_fallback=False)
            calls = result.get('calls') or []
            if len(calls)!=1 or calls[0]['name']!='connection_check' or calls[0]['input']!={'value':'ready'}:
                raise ModelFailure('tool_protocol','The model did not preserve the multi-turn tool protocol.')
            receipts.append(result.get('provenance') or {})
            # Preserve the full assistant envelope, including opaque provider
            # reasoning/signature fields, followed by the exact matching result.
            messages += [result['message'],{'role':'tool','tool_call_id':calls[0]['id'],
                'content':'{"ok":true,"instruction":"Call connection_check with value ready again to confirm receipt."}'}]
        identity = validate_qualification(config, receipts)
    except (ModelFailure, ValueError) as exc:
        if candidate:
            await db.update("model_config_candidates", {"active": False, "tested_at": None}, role=role, version=config["version"])
        if isinstance(exc, ValueError):
            raise ModelFailure('configuration', 'The context capacity and token reservations cannot fit the connection check. Review the saved model settings.') from None
        if said := reason_given(exc.diagnostic):
            raise ModelFailure(exc.category, f'{exc} The service said: {said}', exc.diagnostic, exc.status_code) from None
        raise
    if not candidate:
        return {'ok': True, 'activeConnectionUnchanged': True}
    from datetime import datetime, timezone
    rows = await db.update("model_config_candidates", {"tested_at": datetime.now(timezone.utc).isoformat(),
        'qualification':{'protocol':'multi_turn_tools_v1','configurationVersion':config['version'],
                         'turns':receipts,'competenceQualified':False, **identity}}, role=role, version=config["version"])
    if not rows:
        raise HTTPException(409, "The configuration changed. Test the current version.")
    return {"ok": True}
