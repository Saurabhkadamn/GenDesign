'use client';
import { useEffect, useState } from 'react';
import type { AppSettings, ModelConfigView } from '@forma/core';
import { api, post } from '@/lib/api';
import type { Pack, Plan, Used } from './workspace-panel';

type Row = { id: string; name: string; plan: string; active: boolean; payment: string | null; createdAt: string; owner: string | null; used: Used };
type Data = { workspaces: Row[]; plans: Plan[]; packs: Pack[] };
const LIMITS = [['price_usd', 'Price, $ a month'], ['ai_usd', 'AI limit, $'], ['cad_jobs', 'CAD work'], ['projects', 'Projects'], ['members', 'People'], ['storage_mb', 'Files, MB']] as const;
type Health = { errors: { place: string; kind: string; created_at: string }[]; backups: { name: string; url: string }[] };

/** The last errors, and the daily copies of the database. */
function HealthPanel() {
  const [data, setData] = useState<Health | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<Health>('admin/health').then((d) => active && setData(d)).catch((e: Error) => active && setError(e.message));
    return () => { active = false; };
  }, []);
  return (
    <>
      <h3>Last errors</h3>
      {error ? <p className="hm-notice bad" role="alert">{error}</p> : !data ? <p className="muted-copy">Loading…</p> : data.errors.length === 0 ? <p className="muted-copy">No errors in the last 30 days.</p>
        : data.errors.map((e, i) => <div className="ws-row" key={i}><span><strong>{e.place}</strong><small>{e.kind}, {new Date(e.created_at).toLocaleString()}</small></span></div>)}
      <h3>Daily backups</h3>
      <p className="muted-copy">One copy of the database for each of the last 7 days. It holds private customer data, so keep a downloaded copy safe. Uploaded and exported files are not in it.</p>
      {data?.backups.length === 0 && <p className="muted-copy">No backup was made yet.</p>}
      {data?.backups.map((b) => <div className="ws-row" key={b.name}><span><strong>{b.name.slice(0, 10)}</strong></span><a className="export-btn" href={b.url}>Download</a></div>)}
    </>
  );
}
const amount = (value: FormDataEntryValue | null) => (value === null || value === '' ? null : Number(value));

/** For the administrator: who has a workspace, which plan it has, and what each plan allows. */
export function CustomersPanel({ settings, model, onSettings }: { settings: AppSettings; model?: ModelConfigView; onSettings: (s: AppSettings) => void }) {
  const [data, setData] = useState<Data | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    api<Data>('admin/workspaces').then((d) => active && setData(d)).catch((e: Error) => active && setNotice({ text: e.message, bad: true }));
    return () => { active = false; };
  }, []);
  const act = async (work: () => Promise<unknown>, text: string) => {
    setBusy(true);
    setNotice(null);
    try {
      await work();
      setData(await api<Data>('admin/workspaces'));
      setNotice({ text });
    } catch (e) { setNotice({ text: (e as Error).message, bad: true }); } finally { setBusy(false); }
  };
  const name = model?.model_id, price = name ? settings.aiPrices?.[name] : undefined;
  return (
    <div className="ws">
      {notice && <p className={`hm-notice ${notice.bad ? 'bad' : ''}`} role={notice.bad ? 'alert' : 'status'}>{notice.text}</p>}
      <form onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget), own = { ...settings.aiPrices };
        if (name) {
          delete own[name];
          if (form.get('input') !== '') own[name] = { input: Number(form.get('input')), cached: Number(form.get('cached') || form.get('input')), output: Number(form.get('output')) };
        }
        const next = { ...settings, signupsOpen: form.get('open') === 'on', trialMonthlyUsd: Number(form.get('trial')), taskUsd: Number(form.get('task')), aiPrices: own };
        void act(async () => { await post('admin/settings', next); onSettings(next); }, 'Saved.');
      }}>
        <h3>Sign-up</h3>
        <label className="toggle-row">Anyone can create an account with the free trial<input name="open" type="checkbox" defaultChecked={settings.signupsOpen ?? false} /></label>
        <label className="ws-field">AI money for all free trials together, $ a month<input name="trial" type="number" min={0} max={100000} step="any" required defaultValue={settings.trialMonthlyUsd ?? 5} /></label>
        <label className="ws-field">AI money for one request in the design chat, $<input name="task" type="number" min={0.05} max={10000} step="any" required defaultValue={settings.taskUsd ?? 3} /></label>
        <p className="muted-copy">At this amount the assistant stops, keeps the last version that works, and the person can continue with a new message. A limit of the plan can stop it earlier.</p>
        {name && <><h3>Price of {name}</h3>
          <p className="muted-copy">In dollars for one million tokens, from the price page of your AI provider. If you leave it empty, OpenRouter prices are read automatically, and for other services a high price is used so that a limit is never passed.</p>
          <div className="ws-grid">{(['input', 'cached', 'output'] as const).map((key) => <label key={key}>{{ input: 'Read', cached: 'Read from cache', output: 'Written' }[key]}<input name={key} type="number" min={0} step="any" defaultValue={price?.[key] ?? ''} /></label>)}</div></>}
        <button className="primary-btn" disabled={busy}>Save</button>
      </form>
      {!data ? !notice && <p className="muted-copy">Loading customers…</p> : <>
        <h3>Workspaces ({data.workspaces.length})</h3>
        {data.workspaces.map((w) => (
          <div className="ws-row" key={w.id}>
            <span><strong>{w.name}</strong><small>{w.owner ?? 'No owner'}. This period: ${Number(w.used.aiUsd).toFixed(2)} AI, {w.used.cadJobs} CAD work, {w.used.projects} projects{w.payment ? `. Payment: ${{ active: 'paid', ending: 'cancelled, still paid', past_due: 'failed' }[w.payment] ?? w.payment}` : ''}{w.active ? '' : '. Paused'}</small></span>
            <select aria-label={`Plan of ${w.name}`} value={w.plan} disabled={busy} onChange={(e) => void act(() => post(`admin/workspaces/${w.id}`, { plan: e.target.value }), `${w.name} has a new plan.`)}>
              {data.plans.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
            <button className="subtle-btn" disabled={busy} onClick={() => void act(() => post(`admin/workspaces/${w.id}`, { active: !w.active }), w.active ? `${w.name} is paused. Its designs are kept.` : `${w.name} works again.`)}>{w.active ? 'Pause' : 'Resume'}</button>
          </div>
        ))}
        <h3>Plans</h3>
        <p className="muted-copy">An empty box means no limit. The product number comes from your Polar account. A payment changes the plan by itself. A plan that you choose above is free for that customer.</p>
        {data.plans.filter((p) => p.id !== 'internal').map((p) => (
          <form key={p.id} className="ws-plan" onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            const limits = Object.fromEntries(LIMITS.map(([key]) => [key, amount(form.get(key))]));
            void act(() => post(`admin/plans/${p.id}`, { ...limits, name: form.get('name'), product_id: form.get('product_id') || null, for_sale: form.get('for_sale') === 'on' }), 'The plan was saved.');
          }}>
            <div className="ws-grid"><label>Name<input name="name" defaultValue={p.name} required maxLength={60} /></label>
              {LIMITS.map(([key, label]) => <label key={key}>{label}<input name={key} type="number" min={key === 'members' ? 1 : 0} step={key.endsWith('usd') ? 'any' : 1} required={key === 'price_usd'} defaultValue={p[key] ?? ''} /></label>)}</div>
            <label className="ws-field">Polar product number<input name="product_id" pattern="[\w\-]{1,100}" placeholder="Empty: not on sale yet" defaultValue={p.product_id ?? ''} /></label>
            <label className="toggle-row">Show this plan to customers<input name="for_sale" type="checkbox" defaultChecked={p.for_sale} /></label>
            <button className="export-btn" disabled={busy}>Save {p.name}</button>
          </form>
        ))}
        <h3>Extra AI use</h3>
        {data.packs.map((k) => (
          <form key={k.id} className="ws-plan" onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            void act(() => post(`admin/packs/${k.id}`, { name: form.get('name'), price_usd: Number(form.get('price_usd')), ai_usd: Number(form.get('ai_usd')), product_id: form.get('product_id') || null, for_sale: form.get('for_sale') === 'on' }), 'Saved. Orders that were already paid keep the AI use they had.');
          }}>
            <div className="ws-grid"><label>Name<input name="name" defaultValue={k.name} required maxLength={60} /></label>
              <label>Price, $ once<input name="price_usd" type="number" min={0} step="any" required defaultValue={k.price_usd} /></label>
              <label>AI use, $<input name="ai_usd" type="number" min={0.01} step="any" required defaultValue={k.ai_usd} /></label></div>
            <label className="ws-field">Polar product number<input name="product_id" pattern="[\w\-]{1,100}" placeholder="Empty: not on sale yet" defaultValue={k.product_id ?? ''} /></label>
            <label className="toggle-row">Show this to customers<input name="for_sale" type="checkbox" defaultChecked={k.for_sale} /></label>
            <button className="export-btn" disabled={busy}>Save {k.name}</button>
          </form>
        ))}
        <HealthPanel />
      </>}
    </div>
  );
}
