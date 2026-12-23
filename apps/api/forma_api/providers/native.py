"""Direct connections to Claude (Messages API) and OpenAI (Responses API).

Both are needed for full use of these models: Claude caches only through its own
API, and new OpenAI models use tools with reasoning only through Responses.

The rest of Forma keeps chats in one format. Each reply also keeps the provider's
own items under ``native``, because hidden reasoning must be sent back unchanged.
"""
import asyncio
import json

import httpx
from langsmith import traceable

from .. import db
from ..tracing import sanitize
from . import caching, openai_compatible as compatible
from .cooldown import with_cooldown
from .openrouter import ModelFailure, _tool_protocol_retry_result
from .provenance import response_provenance

HOME = {"anthropic": "https://api.anthropic.com/v1", "openai": "https://api.openai.com/v1"}


def address(config):
    url = compatible.base_url({"base_url": config.get("base_url") or HOME[config["provider"]]})
    # Claude addresses are often written without the version, such as a gateway or Azure address.
    return url if config["provider"] == "openai" or url.endswith("/v1") else url + "/v1"


def headers(config):
    key = config["api_key"]
    return {"x-api-key": key, "anthropic-version": "2023-06-01"} if config["provider"] == "anthropic" else {"Authorization": f"Bearer {key}"}


def parts(content):
    """(kind, value) for text and pictures."""
    for block in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
        if block["type"] == "image_url":
            yield "picture", block["image_url"]["url"]
        elif block.get("text"):
            yield "text", block["text"]


def own(message, api):
    native = message.get("native") or {}
    return native["items"] if native.get("api") == api else None


def arguments(call):
    value = call["function"]["arguments"]
    return json.loads(value) if isinstance(value, str) else value


# ---- Claude ----------------------------------------------------------------
def claude_request(config, messages, tools, limit):
    def blocks(content):
        out = []
        for kind, value in parts(content):
            if kind == "text":
                out.append({"type": "text", "text": value})
            else:
                head, data = value.split(",", 1)
                out.append({"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}})
        return out
    system, chat = [], []
    for message in messages:
        role = message["role"]
        if role == "system":
            system += blocks(message["content"])
            continue
        if role == "tool":
            role, items = "user", [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}]
        elif role == "assistant":
            items = own(message, "anthropic")
            if items is None:
                items = blocks(message.get("content")) + [
                    {"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": arguments(c)}
                    for c in message.get("tool_calls") or []]
        else:
            items = blocks(message["content"])
        if not items:
            continue
        if chat and chat[-1]["role"] == role:
            chat[-1]["content"] += items
        else:
            chat.append({"role": role, "content": list(items)})
    if caching.enabled(config):
        if system:  # also covers the tools, which come before the instructions
            system[-1] = {**system[-1], "cache_control": caching.MARK}
        if config.get("cache_session") and chat and chat[-1]["role"] == "user":
            chat[-1]["content"][-1] = {**chat[-1]["content"][-1], "cache_control": caching.MARK}
    body = {"model": config["model_id"], "max_tokens": limit, "messages": chat}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "input_schema": t["function"]["parameters"]} for t in tools]
        body["tool_choice"] = {"type": "auto"}
    return "/messages", body


def claude_reply(body):
    if body.get("stop_reason") == "refusal":
        raise ModelFailure("refusal", "The AI model declined this request. Reword it, or choose another model in Settings.")
    items = body["content"]
    calls = [{"id": b["id"], "name": b["name"], "input": b["input"]} for b in items if b["type"] == "tool_use"]
    text = "".join(b["text"] for b in items if b["type"] == "text")
    usage = body.get("usage") or {}
    read, written = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
    counted = {"inputTokens": (usage.get("input_tokens") or 0) + read + written, "outputTokens": usage.get("output_tokens") or 0,
               "cachedTokens": read, "cacheWriteTokens": written}
    return items, text, calls, counted, body.get("stop_reason") in ("max_tokens", "model_context_window_exceeded")


# ---- OpenAI ----------------------------------------------------------------
def openai_request(config, messages, tools, limit):
    system, items = [], []
    for message in messages:
        if message["role"] == "system":
            system += [value for _, value in parts(message["content"])]
        elif message["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": message["content"]})
        elif message["role"] == "assistant":
            saved = own(message, "openai")
            if saved is None:
                saved = [{"role": "assistant", "content": message["content"]}] if message.get("content") else []
                saved += [{"type": "function_call", "call_id": c["id"], "name": c["function"]["name"],
                           "arguments": json.dumps(arguments(c))} for c in message.get("tool_calls") or []]
            items += saved
        else:
            items.append({"role": "user", "content": [
                {"type": "input_text", "text": value} if kind == "text" else {"type": "input_image", "image_url": value}
                for kind, value in parts(message["content"])]})
    # Nothing is stored at the provider, so its hidden reasoning travels with the chat in encrypted form.
    body = {"model": config["model_id"], "input": items, "max_output_tokens": limit, "store": False,
            "include": ["reasoning.encrypted_content"]}
    if system:
        body["instructions"] = "\n\n".join(system)
    if tools:
        body["tools"] = [{"type": "function", "name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "parameters": t["function"]["parameters"], "strict": False} for t in tools]
        body["tool_choice"] = "auto"
    if caching.enabled(config) and config.get("cache_session"):
        body["prompt_cache_key"] = config["cache_session"]
    return "/responses", body


def openai_reply(body):
    items = body["output"]
    spoken = [c for i in items if i["type"] == "message" for c in i["content"]]
    text = "".join(c.get("text", "") for c in spoken if c["type"] == "output_text")
    calls = [{"id": i["call_id"], "name": i["name"], "input": json.loads(i["arguments"])}
             for i in items if i["type"] == "function_call" and i.get("status") != "incomplete"]
    if not text and not calls and any(c["type"] == "refusal" for c in spoken):
        raise ModelFailure("refusal", "The AI model declined this request. Reword it, or choose another model in Settings.")
    return items, text, calls, caching.counts(body.get("usage")), body.get("status") == "incomplete"


APIS = {"anthropic": (claude_request, claude_reply), "openai": (openai_request, openai_reply)}


@traceable(name="Direct model chat", run_type="llm", process_inputs=lambda i: sanitize({k: v for k, v in i.items() if k != "sent"}))
async def _send(*, url, sent, body):
    async with asyncio.timeout(compatible._request_deadline_seconds()):
        response = await db.client().post(url, headers=sent, json=body, timeout=compatible._request_timeout())
    return {"status": response.status_code, "body": response.text, "retry_after": response.headers.get("retry-after")}


async def turn(config, messages, tools, *, max_tokens=None, web_search=False, max_searches=0, **_):
    if web_search and max_searches > 0:
        raise ModelFailure("capability", "Web research needs an OpenRouter connection.")
    build, read = APIS[config["provider"]]
    limit = compatible._output_tokens(max_tokens, config.get("max_output_tokens"))
    path, body = build(config, messages, tools, limit)
    try:
        raw = await _send(url=address(config) + path, sent=headers(config), body=body, langsmith_extra={"metadata": {
            "ls_provider": config["provider"], "ls_model_name": config["model_id"], "max_output_tokens": limit}})
    except (httpx.TimeoutException, TimeoutError):
        raise ModelFailure("timeout", "The model exceeded its response timeout. Continue only when ready to retry.") from None
    except httpx.HTTPError:
        raise ModelFailure("connection", "The model connection was interrupted. Continue deliberately to retry.") from None
    if not 200 <= raw["status"] < 300:
        raise with_cooldown(compatible._failure(raw["status"], raw["body"], secret=config["api_key"]), raw)
    data = None
    try:
        data = json.loads(raw["body"])
        if data.get("error"):
            raise compatible._failure(500, json.dumps(data["error"]), secret=config["api_key"])
        items, text, calls, counted, cut = read(data)
        if cut and not calls and not text:
            raise ModelFailure("output_limit", "The model used its whole answer limit before it finished. "
                               "Raise 'Max output tokens' in Settings, or ask for a smaller change.")
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        return _tool_protocol_retry_result(data)
    message = {"role": "assistant", "content": text, "native": {"api": config["provider"], "items": items}}
    if calls:
        message["tool_calls"] = [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                                 for c in calls]
    return {"provenance": response_provenance(config, data, limit), "message": message, "calls": calls, **counted,
            "cost": None, "webSearchRequests": 0}


async def context_length(config):
    """Claude reports how much each model can read. Returns None when it is unknown."""
    if config["provider"] != "anthropic":
        return None
    try:
        response = await db.client().get(f"{address(config)}/models/{config['model_id']}", headers=headers(config), timeout=10)
        return int(response.json()["max_input_tokens"]) if response.is_success else None
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return None
