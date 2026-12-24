# AI models and token cost

An administrator connects models under Settings, Models: choose a service, paste a key, **Save**, **Test**, **Activate**.
The test checks that the model can use tools and that the service answers with the model you asked for.

## What can be connected

| Way | Services |
| --- | --- |
| Claude's own interface (`anthropic`) | Claude, or a company gateway that offers the same interface |
| OpenAI's Responses interface (`openai`) | OpenAI, Azure OpenAI |
| OpenRouter (`openrouter`) | every model on OpenRouter |
| Chat completions (`openai_compatible`) | Gemini, DeepSeek, Mistral, Grok, Qwen, Bedrock, Vercel AI Gateway, Groq, Together, Fireworks, NVIDIA, Ollama, vLLM, LM Studio, LiteLLM and other servers with this interface |

The model must support tool calling. Small models often fail long designs even when the test passes. To see how good a model
is, connect it in the local app and run `node scripts/local/try-model.mjs`: it asks for four machines from different fields and one
change to each, and reports time, failed rules, clashes and cost.

**LiteLLM** is supported as a separate gateway, not as a part of this application. Some of its 2026 releases
([March](https://docs.litellm.ai/blog/security-update-march-2026), [October](https://docs.litellm.ai/blog/security-incident-oct-21-2026))
carried code that stole passwords and keys. If you run it, pin a version you have checked and never use the `latest` image.

## How tokens are saved

A design chat sends its whole history at every step. Providers charge much less for text they have already read, but only when
the request starts with exactly the same text. So the application keeps these rules:

1. Fixed instructions and tools come first, and never contain a date, name or number that changes.
2. During a chat, text is only added at the end. Old tool results are shortened rarely and all at once, not at every step.
3. Claude and hosted Qwen models get cache marks: one after the instructions, one at the newest message. Other providers cache by themselves.
4. All requests of one project carry the same cache name, so they reach the same cache.
5. Hidden reasoning is returned to the provider unchanged, and dropped when the text before it changes.

Turn it off per connection under **Context and data settings, Prompt caching**. Cached text stays with the provider for minutes
to hours; check your agreement if that matters to you.

The Chat tab shows the tokens of the last request. Settings, Models shows 30 days per model. Writing to a cache can cost more than
normal reading, so very short chats may save nothing.

## When a model fails

A busy model is tried again up to four times with a pause. If a chat still has to stop, the last version that rebuilt without
errors is saved, and the next message continues from there.
