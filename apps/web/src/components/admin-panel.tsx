'use client';
import { useEffect, useState } from 'react';
import {
  Check,
  KeyRound,
  LoaderCircle,
  Play,
  Plus,
  ShieldCheck,
  Trash2,
  Users,
  Zap,
} from 'lucide-react';
import { api, post } from '@/lib/api';
import { TracingPanel } from './tracing-panel';
import { CustomersPanel } from './customers-panel';
import { WorkspacePanel } from './workspace-panel';
import { findPreset, PRESETS, presetFor } from './model-presets';
import {
  defaultLimits,
  type AgentRole,
  type AppSettings,
  type ModelConfigView,
  type ModelOptions,
  type Profile,
} from '@forma/core';

type Usage = { model: string; chats: number; input: number; cached: number; written: number; output: number; cost: number | null };

/** Service, address and model name. Choosing a service fills in its address. */
function ServiceFields({ model }: { model?: ModelConfigView }) {
  const [preset, setPreset] = useState(() => presetFor(model?.provider, model?.base_url));
  const [url, setUrl] = useState(model?.base_url ?? preset.url);
  return (
    <>
      <label>
        Service
        <select value={preset.name} onChange={(e) => { const next = findPreset(e.target.value); setPreset(next); setUrl(next.url); }}>
          {PRESETS.map(({ group, items }) => (
            <optgroup key={group} label={group}>{items.map((p) => <option key={p.name}>{p.name}</option>)}</optgroup>
          ))}
        </select>
        {preset.note && <span className="muted-copy">{preset.note}</span>}
      </label>
      <input type="hidden" name="provider" value={preset.provider} />
      {!preset.fixed && (
        <label>
          Address
          <input name="baseUrl" type="url" autoComplete="off" required placeholder="https://models.your-company.com/v1"
            pattern="(?!.*YOUR-).*" title="Replace YOUR-… with your own name" value={url} onChange={(e) => setUrl(e.target.value)} />
        </label>
      )}
      <label>
        Model name
        <input name="modelId" list={preset.provider === 'openrouter' ? 'openrouter-model-options' : undefined} autoComplete="off"
          placeholder={preset.example} defaultValue={model?.model_id ?? ''} required maxLength={160} />
      </label>
    </>
  );
}

function UsageTable({ rows }: { rows: Usage[] }) {
  const number = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
  if (!rows.length) return null;
  return (
    <section className="model-config">
      <div className="model-heading"><strong>Studio token use, last 30 days</strong></div>
      <div style={{ overflowX: 'auto' }}>
        <table className="usage-table">
          <thead><tr><th>Model</th><th>Chats</th><th>Read</th><th>From cache</th><th>Saved to cache</th><th>Written</th><th>Cost</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.model}><th scope="row">{r.model}</th><td>{r.chats}</td><td>{number.format(r.input)}</td>
              <td>{r.input ? `${Math.round((100 * r.cached) / r.input)}%` : '0%'}</td><td>{number.format(r.written)}</td><td>{number.format(r.output)}</td>
              <td>{r.cost === null ? 'Not reported' : `$${Number(r.cost).toFixed(2)}`}</td></tr>
          ))}</tbody>
        </table>
      </div>
      <p className="muted-copy">Text read from the cache costs a small part of the normal price. The exact discount depends on the provider.</p>
    </section>
  );
}

export function AdminPanel() {
  const [tab, setTab] = useState<'models' | 'controls' | 'users' | 'customers' | 'workspace' | 'tracing'>('models');
  const [models, setModels] = useState<ModelConfigView[]>([]);
  const [modelOptions, setModelOptions] = useState<ModelOptions | null>(null);
  const [catalogNotice, setCatalogNotice] = useState('');
  const [users, setUsers] = useState<Profile[]>([]);
  const [usage, setUsage] = useState<Usage[]>([]);
  const [settings, setSettings] = useState<AppSettings>({
    emergencyStop: false,
    engineeringEnabled: true,
    surfacingEnabled: true,
    limits: defaultLimits,
    signupsOpen: false,
    trialMonthlyUsd: 5,
    taskUsd: 3,
    aiPrices: {},
  });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [resetUser, setResetUser] = useState<string | null>(null);
  async function load() {
    const [m, s, u] = await Promise.all([
      api<ModelConfigView[]>('admin/models'),
      api<AppSettings>('admin/settings'),
      api<Profile[]>('admin/users'),
    ]);
    setModels(m);
    setSettings(s);
    setUsers(u);
    setLoaded(true);
  }
  useEffect(() => {
    let active = true;
    api<Usage[]>('admin/usage').then((rows) => active && setUsage(rows)).catch(() => undefined);
    // Catalog outages must not prevent account management or emergency-stop access.
    api<ModelOptions>('admin/model-options')
      .then((options) => {
        if (active) setModelOptions(options);
      })
      .catch(() => {
        if (active)
          setCatalogNotice(
            'The model catalog is unavailable. You can still enter an exact model ID and test it.',
          );
      });
    Promise.all([
      api<ModelConfigView[]>('admin/models'),
      api<AppSettings>('admin/settings'),
      api<Profile[]>('admin/users'),
    ])
      .then(([m, s, u]) => {
        if (active) {
          setModels(m);
          setSettings(s);
          setUsers(u);
          setLoaded(true);
        }
      })
      .catch((e) => {
        if (active) setNotice(e.message);
      });
    return () => {
      active = false;
    };
  }, []);
  async function act(fn: () => Promise<unknown>, message = 'Saved.') {
    setBusy(true);
    setNotice('');
    try {
      await fn();
      await load();
      setNotice(message);
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="admin-panel">
      <div className="admin-tabs">
        <button className={tab === 'models' ? 'active' : ''} onClick={() => setTab('models')}>
          <KeyRound size={14} />
          Models
        </button>
        <button className={tab === 'controls' ? 'active' : ''} onClick={() => setTab('controls')}>
          <Zap size={14} />
          Execution
        </button>
        <button className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}>
          <Users size={14} />
          Accounts
        </button>
        <button className={tab === 'customers' ? 'active' : ''} onClick={() => setTab('customers')}>Customers</button>
        <button className={tab === 'workspace' ? 'active' : ''} onClick={() => setTab('workspace')}>My workspace</button>
        <button className={tab === 'tracing' ? 'active' : ''} onClick={() => setTab('tracing')}>Traces</button>
      </div>
      {tab === 'tracing' && <TracingPanel />}
      {tab === 'workspace' && <WorkspacePanel />}
      {loaded && tab === 'customers' && (
        <CustomersPanel settings={settings} model={models.find((m) => m.role === 'cad') ?? models.find((m) => m.role === 'coordinator')} onSettings={setSettings} />
      )}
      {!loaded && !notice && <p className="muted-copy">Loading settings…</p>}
      {loaded && tab === 'models' && (
        <div className="model-settings">
          <p className="muted-copy">
            Set the default connection, then optionally override it for a specialist. Models must
            pass a tool-calling test before activation.
          </p>
          {modelOptions && (
            <p className="muted-copy" role={modelOptions.syntheticNemotronTesting ? 'alert' : undefined}>
              {modelOptions.freeOnly
                ? 'Free-only testing is enabled. Paid inference is blocked on the server.'
                : 'Choose any service and any model, paid or free. The provider bills you directly.'}{' '}
              The test checks whether the model can use the CAD tools.
              {modelOptions.syntheticNemotronTesting &&
                ' Temporary Nemotron testing is enabled: NVIDIA may retain synthetic test prompts. Do not enter private project data.'}
            </p>
          )}
          {catalogNotice && (
            <p className="muted-copy" role="status">
              {catalogNotice}
            </p>
          )}
          <datalist id="openrouter-model-options">
            {modelOptions?.models.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </datalist>
          {(['coordinator', 'cad', 'engineering'] as AgentRole[]).map((role) => {
            const model = models.find((m) => m.role === role);
            const working = model?.pending ? model.activeConfig : model;
            const connected = Boolean(working?.active && working?.tested_at);
            return (
              <section className="model-config" key={`${role}-${model?.version}`}>
                <div className="model-heading">
                  <strong>
                    {role === 'coordinator'
                      ? 'Default model'
                      : role === 'cad'
                        ? 'CAD specialist'
                        : 'Engineering specialist'}
                  </strong>
                  <span className={`status-chip ${connected ? '' : 'neutral'}`}>
                    {connected
                      ? model?.pending ? 'Active · changes pending' : 'Active'
                      : role !== 'coordinator'
                        ? 'Inherits default'
                        : model
                          ? 'Not active'
                          : 'Not configured'}
                  </span>
                </div>
                {model && (
                  <div className="model-summary">
                    <span>{presetFor(model.provider, model.base_url).name}</span>
                    <span>{model.model_id}</span>
                    {Boolean(model.qualification?.resolvedModel) && model.qualification!.resolvedModel !== model.model_id && <span>Answers as {String(model.qualification!.resolvedModel)}</span>}
                    <code>{model.key_hint}</code>
                  </div>
                )}
                {model?.pending && connected && <p className="muted-copy">
                  Currently using {String(working?.model_id)}. The edited connection will take over after testing and activation.
                </p>}
                {model && role !== 'coordinator' && !connected && (
                  <p className="muted-copy">
                    Uses the active default model. This saved override takes effect after testing and activation.
                  </p>
                )}
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const form = e.currentTarget;
                    const data = new FormData(form);
                    void act(async () => {
                      await post('admin/models', {
                        role,
                        provider: data.get('provider'),
                        baseUrl: data.get('baseUrl'),
                        modelId: data.get('modelId'),
                        maxTokens: data.get('maxTokens') ? Number(data.get('maxTokens')) : null,
                        contextLength: data.get('contextLength') ? Number(data.get('contextLength')) : null,
                        reasoningTokenReserve: Number(data.get('reasoningTokenReserve') || 0),
                        dataCollection: data.get('dataCollection') ?? undefined,
                        promptCache: data.get('promptCache'),
                        apiKeys: data.getAll('apiKeys')
                          .map(String)
                          .map((key) => key.trim())
                          .filter(Boolean),
                      });
                      form.reset();
                    }, 'Connection saved. Test it before activation.');
                  }}
                >
                  <ServiceFields model={model} />
                  <label>
                    API key
                    <input
                      name="apiKeys"
                      type="password"
                      autoComplete="new-password"
                      placeholder={model ? 'Leave blank to keep the saved key' : 'Enter the provider API key'}
                      minLength={10}
                    />
                    <span className="muted-copy">A model on your own server (Ollama, vLLM, LM Studio) often needs no key. Leave this blank and enter its address above.</span>
                  </label>
                  {[2, 3].map((number) => (
                    <label key={number}>
                      Optional fallback key {number - 1}
                      <input name="apiKeys" type="password" autoComplete="new-password" minLength={10} />
                    </label>
                  ))}
                  <p className="muted-copy">Provider rate limits pause the request until retry is allowed. Saved work stays available.</p>
                  <label>
                    Max output tokens
                    <input
                      name="maxTokens"
                      type="number"
                      min={16}
                      max={131072}
                      step={1}
                      inputMode="numeric"
                      placeholder="Provider default"
                      defaultValue={model?.max_output_tokens ?? ''}
                    />
                    <span className="muted-copy">Optional. The server uses this cap for normal requests; the connection test stays at 2,048.</span>
                  </label>
                  <details><summary>Context and data settings</summary>
                    <label>Model context capacity (tokens)
                      <input name="contextLength" type="number" min={4096} step={1}
                        defaultValue={model?.context_length ?? ''} placeholder="Found automatically when known" />
                    </label>
                    <label>Reserved reasoning tokens
                      <input name="reasoningTokenReserve" type="number" min={0} step={1}
                        defaultValue={model?.reasoning_token_reserve ?? 0} />
                    </label>
                    <label>Prompt caching
                      <select name="promptCache" defaultValue={model?.prompt_cache ?? 'auto'}>
                        <option value="auto">Automatic (recommended)</option>
                        <option value="off">Off</option>
                      </select>
                      <span className="muted-copy">Lets the provider reuse text it has already read in the same chat, at a lower price.</span>
                    </label>
                    <label>OpenRouter provider data collection
                      <select name="dataCollection" defaultValue={model?.data_collection ?? 'deny'}>
                        <option value="deny">Require endpoints that disable collection</option>
                        <option value="allow">Allow provider collection policies</option>
                      </select>
                    </label>
                    <p className="muted-copy">Context capacity controls how much history fits in each request. Direct provider data handling follows your agreement with that provider.</p>
                  </details>
                  <div className="model-actions">
                    <button className="primary-btn" disabled={busy}>
                      Save connection
                    </button>
                    {model && (
                      <>
                        <button
                          className="subtle-btn"
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void act(
                              () => post(`admin/models/${role}/test`),
                              'Connection and tool calling passed.',
                            )
                          }
                        >
                          <Play size={12} />
                          Test
                        </button>
                        <button
                          className="subtle-btn"
                          type="button"
                          disabled={busy || !model.pending || !model.tested_at}
                          onClick={() =>
                            void act(
                              () => post(`admin/models/${role}/activate`),
                              'Model activated.',
                            )
                          }
                        >
                          <Check size={13} />
                          Activate
                        </button>
                        <button
                          className="icon-btn"
                          type="button"
                          aria-label={`Remove ${role} connection`}
                          disabled={busy}
                          onClick={() =>
                            void act(
                              () => api(`admin/models/${role}`, { method: 'DELETE' }),
                              'Connection removed.',
                            )
                          }
                        >
                          <Trash2 size={14} />
                        </button>
                      </>
                    )}
                  </div>
                </form>
              </section>
            );
          })}
          <UsageTable rows={usage} />
          <div className="security-note">
            <ShieldCheck size={15} />
            Keys are encrypted on the server and cannot be read back by the browser.
          </div>
        </div>
      )}
      {loaded && tab === 'controls' && (
        <form
          className="execution-settings"
          onSubmit={(e) => {
            e.preventDefault();
            void act(() => post('admin/settings', settings), 'Execution controls saved.');
          }}
        >
          <div className={`emergency-control ${settings.emergencyStop ? 'stopped' : ''}`}>
            <div>
              <strong>Emergency stop</strong>
              <p>Pause new work and stop active runs at their next execution boundary.</p>
            </div>
            <input
              aria-label="Emergency stop"
              type="checkbox"
              checked={settings.emergencyStop}
              onChange={(e) => setSettings((s) => ({ ...s, emergencyStop: e.target.checked }))}
            />
          </div>
          <label className="toggle-row">
            Engineering calculations
            <input
              type="checkbox"
              checked={settings.engineeringEnabled}
              onChange={(e) => setSettings((s) => ({ ...s, engineeringEnabled: e.target.checked }))}
            />
          </label>
          <label className="toggle-row">
            Surface modeling
            <input
              type="checkbox"
              checked={settings.surfacingEnabled}
              onChange={(e) => setSettings((s) => ({ ...s, surfacingEnabled: e.target.checked }))}
            />
          </label>
          <div className="limits-grid">
            {(
              [
                { key: 'maxModelCalls', label: 'Model calls per request', min: 1, max: 60 },
                { key: 'maxRepairs', label: 'Automatic repair attempts', min: 0, max: 3 },
                {
                  key: 'commandTimeoutSeconds',
                  label: 'Command timeout (seconds)',
                  min: 30,
                  max: 300,
                },
                {
                  key: 'retainedExports',
                  label: 'Revisions with retained exports',
                  min: 1,
                  max: 10,
                },
                {
                  key: 'monthlySandboxSeconds',
                  label: 'Monthly sandbox seconds',
                  min: 60,
                  max: 18000,
                },
              ] as const
            ).map(({ key, label, min, max }) => (
              <label key={key}>
                {label}
                <input
                  type="number"
                  value={settings.limits[key]}
                  min={min}
                  max={max}
                  required
                  onChange={(e) =>
                    setSettings((s) => ({
                      ...s,
                      limits: { ...s.limits, [key]: Number(e.target.value) },
                    }))
                  }
                />
              </label>
            ))}
          </div>
          <p className="muted-copy">
            One active design run globally. Compute reservations are conservative application
            limits, not provider billing estimates.
          </p>
          <button className="primary-btn" disabled={busy}>
            Save execution controls
          </button>
        </form>
      )}
      {loaded && tab === 'users' && (
        <div className="account-settings">
          {users.map((user) => (
            <div className="account-row" key={user.id}>
              <span className="avatar">{user.display_name[0]}</span>
              <div>
                <strong>{user.display_name}</strong>
                <small>
                  {user.email} · {user.role}
                </small>
              </div>
              {user.role !== 'admin' && (
                <>
                  <button
                    className="subtle-btn"
                    disabled={busy}
                    onClick={() =>
                      void act(() => post(`admin/users/${user.id}`, { active: !user.active }))
                    }
                  >
                    {user.active ? 'Disable' : 'Enable'}
                  </button>
                  <button
                    className="subtle-btn"
                    disabled={busy}
                    onClick={() => setResetUser(user.id)}
                  >
                    Reset password
                  </button>
                </>
              )}
            </div>
          ))}
          {resetUser && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const form = e.currentTarget;
                const password = new FormData(form).get('password');
                void act(async () => {
                  await post(`admin/users/${resetUser}`, { password });
                  form.reset();
                  setResetUser(null);
                }, 'Password reset. Share the temporary password securely; the engineer must change it at sign-in.');
              }}
            >
              <h3>Reset {users.find((user) => user.id === resetUser)?.display_name}’s password</h3>
              <label>
                New temporary password
                <input
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  minLength={12}
                  maxLength={128}
                  required
                />
              </label>
              <div className="model-actions">
                <button className="primary-btn" disabled={busy}>
                  Reset password
                </button>
                <button type="button" className="subtle-btn" onClick={() => setResetUser(null)}>
                  Cancel
                </button>
              </div>
            </form>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const form = e.currentTarget;
              const data = new FormData(form);
              void act(async () => {
                await post('admin/users', {
                  name: data.get('name'),
                  email: data.get('email'),
                  password: data.get('password'),
                });
                form.reset();
              }, 'Account created. Share the temporary password securely.');
            }}
          >
            <h3>Invite an engineer</h3>
            <label>
              Name
              <input name="name" required maxLength={80} />
            </label>
            <label>
              Email
              <input name="email" type="email" required />
            </label>
            <label>
              Temporary password
              <input
                name="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={12}
              />
            </label>
            <p className="muted-copy">
              No email is sent. The engineer must change this password before accessing projects.
            </p>
            <button className="primary-btn" disabled={busy}>
              <Plus size={14} />
              Create account
            </button>
          </form>
        </div>
      )}
      {notice && (
        <div className="notice" role="status">
          {busy && <LoaderCircle className="spin" size={14} />} {notice}
        </div>
      )}
      <div className="admin-footer">
        <span>Private testing · no automatic upgrades</span>
        <button
          className="subtle-btn"
          onClick={async () => {
            await post('auth/logout');
            window.location.reload();
          }}
        >
          Sign out
        </button>
      </div>
    </div>
  );
}
