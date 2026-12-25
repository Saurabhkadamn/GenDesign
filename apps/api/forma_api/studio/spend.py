"""The price of one AI call: reserved before the call, corrected after it."""
import json
import time

import httpx
from langsmith import tracing_context

from .. import db, models
from ..contracts import AppSettings

# US dollars per million tokens, used when the administrator has not entered the model's price. High on purpose.
SAFE = {"input": 5.0, "cached": 5.0, "output": 25.0}
PICTURE = 3000
# How long one answer may be, in tokens. A connection lasts at most 240 seconds, so a slow model gets shorter answers
# and a fast one longer answers. An answer that does not fit in the time is lost, but still paid.
FIRST, SHORTEST, LONGEST, SECONDS = 16000, 4000, 32000, 200
UNBILLED = ("rate_limit", "overloaded", "context_overflow", "configuration", "free_only")


async def price(config) -> dict:
    row = await db.one("app_settings", {"id": "eq.true"})
    own = (row["settings"].get("aiPrices") or {}).get(config["model_id"])
    if own:
        return own
    if config.get("provider", "openrouter") == "openrouter":
        try:
            listed = next((m["pricing"] for m in await models.catalog() if m["id"] == config["model_id"]), None)
            if listed:
                full = float(listed["prompt"]) * 1e6
                found = {"input": full, "cached": float(listed.get("input_cache_read") or listed["prompt"]) * 1e6,
                         "output": float(listed["completion"]) * 1e6}
                if min(found.values()) >= 0:  # a router lists -1, because its price depends on the model it picks
                    return found
        except (models.ModelFailure, httpx.HTTPError, KeyError, TypeError, ValueError):
            pass
    return SAFE


def input_tokens(messages, tools) -> int:
    """A little too high on purpose: three characters per token."""
    pictures = sum(1 for m in messages if m.get("picture"))
    return (len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools))) // 3 + pictures * PICTURE


def actual(result, rates) -> float:
    if result.get("cost") is not None:
        return float(result["cost"])
    read, cached = result.get("inputTokens") or 0, result.get("cachedTokens") or 0
    # Saving text to a cache can cost a quarter more than reading it.
    fresh, saved = max(read - cached, 0), result.get("cacheWriteTokens") or 0
    return (fresh * rates["input"] + saved * rates["input"] * 0.25 + cached * rates["cached"]
            + (result.get("outputTokens") or 0) * rates["output"]) / 1e6


async def used(job) -> float:
    """The part of its budget that this request has used: 1 is all of it. A running call counts with its highest cost."""
    settings = (await db.one("app_settings", {"id": "eq.true"}))["settings"]
    rows = await db.rest("ai_usage", params={"job_id": f"eq.{job['id']}", "select": "usd"})
    return round(sum(float(row["usd"]) for row in rows) / float(settings.get("taskUsd") or AppSettings().taskUsd), 6)


def longest_answer(speed) -> int:
    """speed: tokens a second that this model wrote so far in this chat, or None."""
    return FIRST if not speed else int(min(max(speed * SECONDS, SHORTEST), LONGEST))


async def paid_turn(job, config, messages, sent, tools, speed=None):
    """Ask the model only when the workspace can pay for the longest possible answer."""
    rates = await price(config)
    held = await db.rpc("reserve_ai", {"p_job": job["id"], "p_model": config["model_id"], "p_input_usd": input_tokens(messages, tools) * rates["input"] * 1.25 / 1e6,
                                       "p_token_usd": rates["output"] / 1e6, "p_tokens": longest_answer(speed)})
    started = time.monotonic()
    try:
        # Customers' designs never go to the tracing service, also when it is on for our own workspaces.
        with tracing_context(enabled=None if held.get("own") else False):
            result = await models.turn(config, sent, tools, max_tokens=held["tokens"])
    except models.ModelFailure as exc:
        if exc.category in UNBILLED:
            await settle(held, 0, {})
        raise  # after any other failure the provider may still charge, so the reserved cost stays
    seconds, written = time.monotonic() - started, result.get("outputTokens") or 0
    if written >= 500:  # the start of a short answer says little about the speed
        result = {**result, "speed": written / max(seconds, 0.1)}
    if (result.get("fallback") or {}).get("to"):  # another model answered, at its own price
        rates = await price({**config, "model_id": result["fallback"]["to"]})
    if result.get("cost") is not None or result.get("inputTokens"):  # without a count the reserved cost stays
        await settle(held, actual(result, rates), result)
    return result


async def settle(held, usd, result):
    await db.rpc("settle_ai", {"p_id": held["id"], "p_usd": round(usd, 8), "p_input": result.get("inputTokens") or 0,
                               "p_cached": result.get("cachedTokens") or 0, "p_output": result.get("outputTokens") or 0})
