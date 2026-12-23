"""Prompt caching: pay full price for new text only.

A provider can reuse the start of a request when it is byte-for-byte the same as
an earlier one. So the rules are: keep tools and instructions fixed, only add to
the end of a chat, and mark the reusable end where a provider needs a mark.

- Claude and Qwen need marks. OpenAI, Gemini, DeepSeek, Grok, vLLM and most
  others find the repeated start by themselves.
- A chat that only grows (``cache_session``) is also marked at its newest
  message. Other callers rewrite their history, so only their instructions are
  marked: a mark on text that never repeats costs more, not less.
"""
import hashlib
import re

MARK = {"type": "ephemeral"}
CLAUDE = re.compile("claude", re.I)
QWEN = re.compile(r"qwen3?[.\d]*-(max|plus|coder)", re.I)


def session(value) -> str:
    """A stable name for one chat that tells the provider nothing about it."""
    return "chat-" + hashlib.sha256(str(value).encode()).hexdigest()[:40]


def enabled(config) -> bool:
    return config.get("prompt_cache", "auto") != "off"


def needs_marks(config) -> bool:
    model = str(config.get("model_id", ""))
    hosted = config.get("provider", "openrouter") == "openrouter" or "aliyuncs.com" in (config.get("base_url") or "")
    return bool(CLAUDE.search(model) or (hosted and QWEN.search(model)))


def marked(config, messages):
    """Chat-completions messages with cache marks, for models that need them."""
    if not enabled(config) or not needs_marks(config):
        return messages
    out = list(messages)
    places = {max((i for i, m in enumerate(out) if m["role"] == "system"), default=None)}
    if config.get("cache_session") and out and out[-1]["role"] != "assistant":
        places.add(len(out) - 1)
    for i in places - {None}:
        content = out[i].get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else [dict(b) for b in content or []]
        if blocks and (blocks[-1].get("type") != "text" or blocks[-1].get("text")):
            blocks[-1]["cache_control"] = MARK
            out[i] = {**out[i], "content": blocks}
    return out


def counts(usage) -> dict:
    """The same four numbers from every provider's usage report. Input includes cached text."""
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}

    def number(*values):
        return next((int(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)), 0)
    return {"inputTokens": number(usage.get("prompt_tokens"), usage.get("input_tokens")),
            "outputTokens": number(usage.get("completion_tokens"), usage.get("output_tokens")),
            "cachedTokens": number(details.get("cached_tokens"), usage.get("cache_read_input_tokens"),
                                   usage.get("prompt_cache_hit_tokens"), usage.get("cached_tokens")),
            "cacheWriteTokens": number(details.get("cache_write_tokens"), usage.get("cache_creation_input_tokens"))}
