/** Ready addresses, so an administrator only chooses a name and pastes a key. */
export type Preset = { name: string; provider: string; url: string; example: string; fixed?: boolean; note?: string };
const compatible = (name: string, url: string, example: string, note?: string): Preset => ({ name, provider: 'openai_compatible', url, example, note });
export const PRESETS: { group: string; items: Preset[] }[] = [
  { group: 'Direct', items: [
    { name: 'Claude (Anthropic)', provider: 'anthropic', url: '', example: 'claude-opus-5-6', fixed: true },
    { name: 'OpenAI', provider: 'openai', url: '', example: 'the exact model name', fixed: true },
    compatible('Google Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai', 'the exact model name'),
    compatible('DeepSeek', 'https://api.deepseek.com/v1', 'the exact model name'),
    compatible('Mistral', 'https://api.mistral.ai/v1', 'the exact model name'),
    compatible('xAI Grok', 'https://api.x.ai/v1', 'the exact model name'),
    compatible('Alibaba Qwen', 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1', 'the exact model name'),
  ] },
  { group: 'Many models with one key', items: [
    { name: 'OpenRouter', provider: 'openrouter', url: '', example: 'maker/model', fixed: true },
    compatible('Vercel AI Gateway', 'https://ai-gateway.vercel.sh/v1', 'maker/model'),
    compatible('Groq', 'https://api.groq.com/openai/v1', 'the exact model name'),
    compatible('Together', 'https://api.together.xyz/v1', 'maker/model'),
    compatible('Fireworks', 'https://api.fireworks.ai/inference/v1', 'accounts/fireworks/models/name'),
    compatible('NVIDIA', 'https://integrate.api.nvidia.com/v1', 'maker/model'),
  ] },
  { group: 'Your company cloud', items: [
    { name: 'Azure OpenAI', provider: 'openai', url: 'https://YOUR-RESOURCE.openai.azure.com/openai/v1', example: 'your deployment name' },
    compatible('Amazon Bedrock', 'https://bedrock-runtime.YOUR-REGION.amazonaws.com/openai/v1', 'the Bedrock model name'),
    { name: 'Claude through a gateway', provider: 'anthropic', url: 'https://YOUR-GATEWAY', example: 'the name on your gateway' },
  ] },
  { group: 'Your own server', items: [
    compatible('Ollama', 'http://127.0.0.1:11434/v1', 'the name shown by "ollama list"'),
    compatible('vLLM', 'http://127.0.0.1:8000/v1', 'the served model name'),
    compatible('LM Studio', 'http://127.0.0.1:1234/v1', 'the loaded model name'),
    compatible('LiteLLM gateway', 'http://127.0.0.1:4000/v1', 'the name on your gateway', 'Install a version you have checked. Two sets of LiteLLM releases carried password-stealing code in 2026.'),
    compatible('Any other OpenAI-style address', '', 'the exact model name'),
  ] },
];
const all = PRESETS.flatMap((g) => g.items);
const host = (url: string) => url.replace(/^https?:\/\//, '').split('/')[0];
/** The preset that a saved connection was made from. */
export function presetFor(provider = 'openrouter', url?: string | null) {
  return all.find((p) => p.provider === provider && (url ? p.url && host(p.url) === host(url) : p.fixed))
    ?? (provider === 'openai' ? all.find((p) => p.name === 'Azure OpenAI')! : provider === 'anthropic' ? all.find((p) => p.name === 'Claude through a gateway')! : all[all.length - 1]);
}
export const findPreset = (name: string) => all.find((p) => p.name === name)!;
