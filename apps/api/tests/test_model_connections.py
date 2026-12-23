"""Direct Claude and OpenAI connections, prompt caching and model names."""
import json

import httpx
import pytest

from forma_api import db, models
from forma_api.providers import caching, native, openai_compatible as compatible
from forma_api.providers.capabilities import same_model, validate_qualification
from forma_api.providers.tool_history import normalized_tool_history
from forma_api.studio import agent, service

TOOLS = [{"type": "function", "function": {"name": "edit", "description": "Edit", "parameters": {"type": "object", "properties": {}}}}]
CLAUDE = {"provider": "anthropic", "base_url": None, "model_id": "claude-opus-5-6", "api_key": "test-key-000", "cache_session": "chat-1"}
OPENAI = {**CLAUDE, "provider": "openai", "model_id": "gpt-6.2-sol"}
START = [{"role": "system", "content": "Rules"}, {"role": "user", "content": "Make a box"}]


@pytest.fixture
def server(monkeypatch):
    class Server:
        sent, answers = [], []

        async def post(self, url, headers, json, **_):
            self.sent.append((url, headers, json))
            status, body = self.answers.pop(0)
            return httpx.Response(status, json=body)
    made = Server()
    made.sent, made.answers = [], []
    monkeypatch.setattr(db, "client", lambda: made)
    compatible._quirks.clear()
    return made


def picture():
    return {"role": "user", "content": [{"type": "text", "text": "Look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}


async def test_claude_reuses_the_start_of_a_chat_and_gets_its_reasoning_back(server):
    first = [{"type": "thinking", "thinking": "", "signature": "s1"}, {"type": "text", "text": "Working"},
             {"type": "tool_use", "id": "t1", "name": "edit", "input": {"a": 1}}]
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 700, "cache_read_input_tokens": 0, "output_tokens": 5}
    server.answers = [(200, {"id": "m1", "model": "claude-opus-5-6", "content": first, "stop_reason": "tool_use", "usage": usage}),
                      (200, {"id": "m2", "model": "claude-opus-5-6", "content": [{"type": "text", "text": "Done"}], "stop_reason": "end_turn",
                             "usage": {**usage, "cache_creation_input_tokens": 40, "cache_read_input_tokens": 700}})]
    one = await models.turn(CLAUDE, START, TOOLS, max_tokens=1000)
    assert one["calls"] == [{"id": "t1", "name": "edit", "input": {"a": 1}}]
    assert (one["inputTokens"], one["cachedTokens"], one["cacheWriteTokens"]) == (710, 0, 700)
    saved = json.loads(json.dumps(one["message"]))  # as it comes back from the database
    two = await models.turn(CLAUDE, [*START, saved, {"role": "tool", "tool_call_id": "t1", "content": "ok"}, picture()], TOOLS, max_tokens=1000)
    assert two["calls"] == [] and two["message"]["content"] == "Done" and two["cachedTokens"] == 700
    (url, sent, a), (_, _, b) = server.sent
    assert url == "https://api.anthropic.com/v1/messages" and sent["x-api-key"] == "test-key-000"
    assert a["system"][-1]["cache_control"] == b["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "top_p", "thinking"} & a.keys()
    assert b["messages"][1] == {"role": "assistant", "content": first}  # unchanged, signature included
    last = b["messages"][2]["content"]
    assert [x["type"] for x in last] == ["tool_result", "text", "image"] and "cache_control" in last[-1]
    # The second request starts with exactly the first one. Marks do not count as text.
    assert strip(b["messages"])[:1] == strip(a["messages"]) and strip(a["system"]) == strip(b["system"]) and a["tools"] == b["tools"]
    assert len([1 for x in walk(b) if "cache_control" in x]) == 2


def walk(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else []:
        yield from walk(item)


def strip(value):
    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k != "cache_control"}
    return [strip(v) for v in value] if isinstance(value, list) else value


async def test_openai_uses_responses_without_storing_the_chat(server):
    items = [{"type": "reasoning", "id": "r1", "encrypted_content": "secret", "summary": []},
             {"type": "function_call", "id": "f1", "call_id": "t1", "name": "edit", "arguments": "{\"a\":1}", "status": "completed"}]
    server.answers = [(200, {"id": "x", "model": "gpt-6.2-sol-2026-11-05", "status": "completed", "output": items, "usage": {
        "input_tokens": 2000, "input_tokens_details": {"cached_tokens": 1500, "cache_write_tokens": 300}, "output_tokens": 9}})] * 2
    one = await models.turn(OPENAI, START, TOOLS, max_tokens=1000)
    assert one["calls"][0]["input"] == {"a": 1}
    assert (one["inputTokens"], one["cachedTokens"], one["cacheWriteTokens"], one["outputTokens"]) == (2000, 1500, 300, 9)
    await models.turn(OPENAI, [*START, one["message"], {"role": "tool", "tool_call_id": "t1", "content": "ok"}, picture()], TOOLS, max_tokens=1000)
    (url, _, a), (_, _, b) = server.sent
    assert url == "https://api.openai.com/v1/responses" and a["store"] is False and a["prompt_cache_key"] == "chat-1"
    assert b["input"][:1] == a["input"] and b["input"][1:3] == items
    assert b["input"][3] == {"type": "function_call_output", "call_id": "t1", "output": "ok"}
    assert [c["type"] for c in b["input"][4]["content"]] == ["input_text", "input_image"]


async def test_direct_connections_explain_refusals_limits_and_errors(server):
    cases = [(CLAUDE, 200, {"content": [], "stop_reason": "refusal"}, "refusal"), (CLAUDE, 200, {"content": [], "stop_reason": "max_tokens"}, "output_limit"),
             (CLAUDE, 529, {"error": {"type": "overloaded_error", "message": "Overloaded"}}, "overloaded"), (OPENAI, 401, {}, "access"),
             (OPENAI, 429, {"error": {"code": "insufficient_quota"}}, "quota"),
             (OPENAI, 200, {"status": "incomplete", "output": [{"type": "reasoning"}]}, "output_limit")]
    for config, status, body, category in cases:
        server.answers = [(status, body)]
        with pytest.raises(models.ModelFailure) as error:
            await models.turn(config, START, TOOLS, max_tokens=1000)
        assert error.value.category == category and "test-key" not in str(error.value) + error.value.diagnostic
    server.answers = [(200, {"content": "wrong"})]
    assert (await models.turn(CLAUDE, START, TOOLS, max_tokens=1000))["protocolRetry"]


def test_marks_go_only_where_a_provider_needs_them():
    chat = [*START, {"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "tool_call_id": "t", "content": "ok"}]
    claude = {"provider": "openrouter", "model_id": "anthropic/claude-sonnet-5.6", "cache_session": "s"}
    marked = [i for i, m in enumerate(caching.marked(claude, chat)) if isinstance(m["content"], list)]
    assert marked == [0, 3] and chat[0]["content"] == "Rules"
    # A caller that rewrites its history only marks the fixed instructions.
    assert [i for i, m in enumerate(caching.marked({**claude, "cache_session": None}, chat)) if isinstance(m["content"], list)] == [0]
    for other in ({"model_id": "openai/gpt-6.2-sol"}, {"prompt_cache": "off"},
                  {"provider": "openai_compatible", "base_url": "http://localhost:8000/v1", "model_id": "Qwen/Qwen3-Coder"}):
        assert caching.marked({**claude, **other}, chat) is chat


@pytest.mark.parametrize("usage,expected", [
    ({"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 80, "cache_write_tokens": 10}}, (100, 80, 10, 5)),
    ({"prompt_tokens": 100, "completion_tokens": 5, "prompt_cache_hit_tokens": 64}, (100, 64, 0, 5)),
    ({"prompt_tokens": 100, "completion_tokens": 5, "cache_read_input_tokens": 60, "cache_creation_input_tokens": 7}, (100, 60, 7, 5)),
    ({"prompt_tokens": 100, "prompt_tokens_details": None}, (100, 0, 0, 0)), (None, (0, 0, 0, 0))])
def test_every_usage_report_is_read_the_same_way(usage, expected):
    found = caching.counts(usage)
    assert (found["inputTokens"], found["cachedTokens"], found["cacheWriteTokens"], found["outputTokens"]) == expected


async def test_a_model_that_refuses_common_fields_is_learned_once(server):
    config = {"provider": "openai_compatible", "base_url": "https://models.example.com/v1", "model_id": "new-model", "api_key": "test-key-000"}
    good = (200, {"model": "new-model", "choices": [{"message": {"content": "Hi"}}], "usage": {"prompt_tokens": 3}})
    server.answers = [(400, {"error": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."}),
                      (400, {"error": "'temperature' does not support 0.2 with this model."}), good, good]
    await models.turn(config, START, TOOLS, max_tokens=1000)
    await models.turn(config, START, TOOLS, max_tokens=1000)
    assert len(server.sent) == 4
    last = server.sent[-1][2]
    assert last["max_completion_tokens"] == 1000 and not {"max_tokens", "temperature"} & last.keys()


def test_model_names_may_carry_a_date_but_never_another_model():
    assert same_model("gpt-6.2-sol", "gpt-6.2-sol-2026-11-05") and same_model("anthropic/claude-x", "claude-x")
    assert not same_model("gpt-6.2", "gpt-6.2-mini") and not same_model("a", None)
    asked = {"provider": "openai_compatible", "base_url": "https://models.example.com/v1", "model_id": "big"}
    with pytest.raises(ValueError, match="different model"):
        validate_qualification(asked, [{"resolvedModel": "small"}] * 2)
    azure = {**asked, "provider": "openai", "base_url": "https://company.openai.azure.com/openai/v1", "model_id": "our-model"}
    assert validate_qualification(azure, [{"resolvedModel": "gpt-6.2-sol"}] * 2)["resolvedModel"] == "gpt-6.2-sol"
    with pytest.raises(ValueError):
        validate_qualification(azure, [{"resolvedModel": "a"}, {"resolvedModel": "b"}])


def test_another_providers_items_are_never_forwarded():
    assert "native" not in normalized_tool_history([{"role": "assistant", "content": "x", "native": {"api": "anthropic", "items": []}}])[0]


def test_old_results_are_shortened_rarely_and_reasoning_goes_with_them():
    state = {"messages": [{"role": "system", "content": "s"}]}
    before, changes = None, 0
    for i in range(80):
        state["messages"] += [{"role": "assistant", "content": "", "native": {"api": "anthropic", "items": [i]}},
                              {"role": "tool", "tool_call_id": str(i), "content": f"{i}" + "x" * 6000}]
        agent.shorten(state, 400_000)
        now = json.dumps(state["messages"][:-2])
        changes += before is not None and now != before
        before = json.dumps(state["messages"])
    assert 1 <= changes <= 6  # it used to change on nearly every step
    assert state["messages"][-1]["content"].endswith("x") and "shortened" in state["messages"][2]["content"]
    assert len(before) < 330_000


async def test_a_busy_model_is_tried_again_and_working_edits_survive_a_failure(monkeypatch):
    from test_studio import BOX, Studio, add, report
    studio = Studio(monkeypatch, [[("edit_design", {"operations": [add(BOX)]})]], [report()])
    answers = ["ok", "rate_limit", "access"]
    normal = studio.turn

    async def turn(*args, **kwargs):
        category = answers.pop(0)
        if category == "ok":
            return {**await normal(*args, **kwargs), "inputTokens": 100, "cachedTokens": 60, "outputTokens": 5}
        error = models.ModelFailure(category, "The provider rejected access.")
        error.retry_after_seconds = 30
        raise error
    monkeypatch.setattr(models, "turn", turn)
    states = [await service.advance("j", "w") for _ in range(4)]
    assert states == ["next", "next", "wait:30", "done"]
    done = studio.finished
    assert done["p_status"] == "done" and done["p_revision"]["model"]["features"] and "last working version is saved" in done["p_reply"]
    assert done["p_result"]["usage"] == {"model": "test", "calls": 1, "input": 100, "cached": 60, "written": 0, "output": 5}


async def test_a_job_whose_server_stopped_is_released(monkeypatch):
    from test_studio import Studio
    studio = Studio(monkeypatch, [], [])
    studio.job |= {"status": "running", "worker": "gone", "updated_at": "2020-01-01T00:00:00Z"}
    assert service.abandoned(studio.job)
    await service.release("j")
    assert studio.finished["p_status"] == "failed" and studio.finished["p_worker"] == "gone"
