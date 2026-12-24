'use client';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Activity, ArrowDownToLine, ChevronUp, Eye, EyeOff, LoaderCircle, PencilRuler, Redo2, Settings, Trash2, Undo2 } from 'lucide-react';
import { api, post } from '@/lib/api';
import { BrandMark } from '../brand-mark';
import { ThemeButton } from '../theme-button';
import { CommandBar, FeatureIcon } from './commands';
import { CalculationsView, PartsListView } from './documents';
import { FeatureForm, freshId, read, show } from './feature-form';
import { ChangeList, ChatPanel, ChecksPanel, FilesPanel, HistoryPanel, Mark, StudyPanel } from './panels';
import { SheetsView, type SheetSpec } from './sheets';
import { VIEWS, type ViewName } from './views';
import { round, type Catalog, type Feature, type Job, type Operation, type Pick, type StudioState } from './types';
import './studio.css';

const StudioViewer = dynamic(() => import('./viewer').then((m) => m.StudioViewer), { ssr: false, loading: () => <div className="viewer-loading">Opening 3D viewer…</div> });
const TABS = { chat: 'Chat', checks: 'Checks', study: 'Simulation', files: 'Files', history: 'History' } as const;
const MAIN = { model: '3D model', drawings: 'Drawings', parts: 'Parts list', calculations: 'Calculations' } as const;
const WORKING: Record<string, string> = { draw: 'Making the drawings', evaluate: 'Rebuilding the design', preview: 'Preparing the preview', simulate: 'Running the simulation', export: 'Making and checking files', inspect: 'Reading the file', chat: 'Thinking' };

export function Studio({ projectId }: { projectId: string }) {
  const base = `studio/${projectId}`;
  const [state, setState] = useState<StudioState | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [notice, setNotice] = useState('');
  const [tab, setTab] = useState<keyof typeof TABS>('chat');
  const [main, setMain] = useState<keyof typeof MAIN>('model');
  const [drafts, setDrafts] = useState<SheetSpec[] | null>(null);
  const [picks, setPicks] = useState<Pick[]>([]);
  const [mode, setMode] = useState<'face' | 'edge'>('face');
  const [editing, setEditing] = useState<{ feature: Feature; isNew: boolean } | null>(null);
  const [glow, setGlow] = useState<string | null>(null);
  const [hidden, setHidden] = useState<string[]>([]);
  const [preview, setPreview] = useState<{ job: Job; operations: Operation[]; message: string } | null>(null);
  const [study, setStudy] = useState<Job | null>(null);
  const [exported, setExported] = useState<Job | null>(null);
  const [undone, setUndone] = useState<number[]>([]);
  const [used, setUsed] = useState<NonNullable<Job['result']>['usage']>();
  const [byHand, setByHand] = useState(() => { try { return localStorage.getItem('by-hand') === 'yes'; } catch { return false; } });
  const [look, setLook] = useState<{ name: ViewName; turn: number }>({ name: 'iso', turn: 0 });

  const load = useCallback(async () => {
    const value = await api<StudioState>(base);
    setState(value);
    setJob(value.active);
    return value;
  }, [base]);
  useEffect(() => {
    let active = true;
    Promise.all([api<Catalog>('studio/catalog'), api<StudioState>(base)])
      .then(([c, s]) => {
        if (!active) return;
        setCatalog(c);
        setState(s);
        setJob(s.active);
      })
      .catch((e: Error) => active && setNotice(e.message));
    return () => {
      active = false;
    };
  }, [base]);

  const watching = job?.id;
  useEffect(() => {
    if (!watching) return;
    let active = true, timer: ReturnType<typeof setTimeout>;
    const check = async () => {
      try {
        const now = await api<Job>(`${base}/jobs/${watching}`);
        if (!active) return;
        if (now.status === 'queued' || now.status === 'running') {
          setJob(now);
          timer = setTimeout(check, 700);
          return;
        }
        if (now.status === 'failed') setNotice(now.result?.message ?? 'The step failed.');
        if (now.status === 'done' && now.kind === 'preview') setPreview((p) => (p ? { ...p, job: now } : p));
        else setPreview(null);
        if (now.status === 'done' && now.kind === 'simulate') { setMain('model'); setStudy(now); }
        if (now.status === 'done' && now.kind === 'export') setExported(now);
        if (now.status === 'done' && now.kind === 'draw') setDrafts(null);
        if (now.status === 'done' && ['evaluate', 'chat', 'draw'].includes(now.kind)) {
          setPicks([]);
          setEditing(null);
          setStudy(null);
          setUndone([]);
        }
        if (now.kind === 'chat') setUsed(now.result?.usage);
        await load();
      } catch (e) {
        if (!active) return;
        setNotice((e as Error).message);
        timer = setTimeout(check, 3000);
      }
    };
    void check();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [watching, base, load]);

  const run = useCallback(async (path: string, body: object, kind: string) => {
    setNotice('');
    try {
      const started = await post<{ job: string }>(`${base}/${path}`, body);
      setJob({ id: started.job, kind, status: 'queued', base_number: 0, created_at: '', request: {}, result: null });
      return true;
    } catch (e) {
      setNotice((e as Error).message);
      return false;
    }
  }, [base]);

  if (!state || !catalog) return <main className="auth-page"><p role={notice ? 'alert' : 'status'}>{notice || 'Opening the design…'}</p></main>;
  const busy = Boolean(job), { model, report, number } = state;
  const edit = async (operations: Operation[], message: string, asPreview = false) => {
    if ((await run('edits', { base: number, operations, message, preview: asPreview }, asPreview ? 'preview' : 'evaluate')) && asPreview)
      setPreview({ operations, message, job: { id: '', kind: 'preview', status: 'queued', base_number: number, created_at: '', request: {}, result: null } });
  };
  const open = async (target: number, forget = true) => {
    setNotice('');
    try {
      await post(`${base}/open`, { base: number, number: target });
      if (forget) setUndone([]);
      setPicks([]);
      setEditing(null);
      setStudy(null);
      setPreview(null);
      await load();
    } catch (e) {
      setNotice((e as Error).message);
    }
  };
  const parent = state.history.find((h) => h.number === number)?.parent_number ?? 0;
  const shown = preview?.job.links ? preview.job : null;
  const upload = async (file: File) => {
    setNotice('');
    try {
      const ticket = await post<{ id: string; uploadUrl: string }>(`${base}/files`, { name: file.name, bytes: file.size });
      const sent = await fetch(ticket.uploadUrl, { method: 'PUT', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } });
      if (!sent.ok) throw new Error('The file could not be uploaded. Try again.');
      await run(`files/${ticket.id}/inspect`, {}, 'inspect');
    } catch (e) {
      setNotice((e as Error).message);
    }
  };
  const status = (id: string) => (shown?.result?.report ?? report)?.features.find((f) => f.id === id);
  const add = (type: string) => setEditing({ isNew: true, feature: { id: freshId(type, model.features.map((f) => f.id)), type, inputs: {} } });
  const empty = !model.features.length;
  const go = (view: keyof typeof MAIN) => { setMain(view); setEditing(null); if (view !== 'model') setStudy(null); };
  const openTab = (key: keyof typeof TABS) => { setTab(key); if (key === 'study') setMain('model'); };  // its faces are chosen in the 3D view
  const turnHand = (on: boolean) => {
    setByHand(on);
    setEditing(null);
    try { localStorage.setItem('by-hand', on ? 'yes' : 'no'); } catch { /* the choice then lasts until the page closes */ }
  };
  const failing = report?.features.filter((f) => f.status === 'error') ?? [];
  const side = byHand || Boolean(report?.instances.length) || failing.length > 0;
  const ask = () => { setTab('chat'); setEditing(null); requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('.st-chat textarea')?.focus()); };

  return (
    <main className={`studio ${main === 'model' && !byHand ? 'open' : ''}`}>
      <header className="st-top">
        <Link className="brand" href="/" aria-label="Back to projects"><BrandMark /></Link>
        <strong title={state.project.name}>{state.project.name}</strong>
        <span className="st-muted">{number ? `Version ${number}` : 'Empty design'}</span>
        <button className="subtle-btn" disabled={busy || !number} onClick={() => { setUndone([...undone, number]); void open(parent, false); }}><Undo2 size={15} />Undo</button>
        <button className="subtle-btn" disabled={busy || !undone.length} onClick={() => { const next = undone[undone.length - 1]; setUndone(undone.slice(0, -1)); void open(next, false); }}><Redo2 size={15} />Redo</button>
        <span className="topbar-spacer" />
        {busy && <span className="st-working" role="status"><LoaderCircle size={14} className="spin" />{job!.progress || WORKING[job!.kind]}…
          <button className="subtle-btn" onClick={() => void post(`${base}/jobs/${job!.id}/cancel`).then(load, (e: Error) => setNotice(e.message))}>Stop</button></span>}
        {report && <button className="st-summary" onClick={() => setTab('checks')}>
          {report.totalMassKg !== null && <span>{round(report.totalMassKg)} kg</span>}
          <span>Clashes <Mark status={report.interference.status} /></span>
          {report.checks.length > 0 && <span>Rules <Mark status={report.checks.some((c) => c.status === 'failed') ? 'failed' : report.checks.some((c) => c.status === 'not_checked') ? 'not_checked' : 'passed'} /></span>}
        </button>}
        <button className="export-btn st-hand" aria-pressed={byHand} title={byHand ? 'Hide the tools and design with the AI' : 'Show the tools, the feature tree, the sizes and the drawing settings'} onClick={() => turnHand(!byHand)}><PencilRuler size={15} />{byHand ? 'Close hand tools' : 'Edit by hand'}</button>
        <button className="export-btn" title="Strength, vibration, buckling and heat (FEA)" onClick={() => { setEditing(null); openTab('study'); }}><Activity size={15} />Simulate</button>
        <button className="export-btn" title="Open a file you have, or make STEP, STL, DXF and other files" onClick={() => { setEditing(null); setTab('files'); }}><ArrowDownToLine size={15} />Import / export</button>
        <Link className="subtle-btn" href="/?settings" aria-label="Settings" title="Settings and AI model"><Settings size={15} /></Link>
        <ThemeButton />
      </header>
      <nav className="st-main" role="tablist" aria-label="Views of the design">{(Object.keys(MAIN) as (keyof typeof MAIN)[]).map((key) => <button key={key} role="tab" aria-selected={main === key} onClick={() => go(key)}>{MAIN[key]}{key === 'drawings' && model.drawings.length > 0 && <small>{model.drawings.length}</small>}{key === 'calculations' && model.calculations.length > 0 && <small>{model.calculations.length}</small>}</button>)}</nav>
      {main === 'model' && byHand && <CommandBar catalog={catalog} busy={busy} onAdd={add} />}
      {notice && <div className="st-notice" role="alert">{notice}<button className="subtle-btn" onClick={() => setNotice('')}>Close</button></div>}

      {main !== 'model' && (
        <section className="st-view st-page" aria-label={MAIN[main]}>
          {main === 'drawings' && <SheetsView state={state} drafts={drafts} busy={busy} byHand={byHand} onDrafts={setDrafts} onDraw={(sheets) => { setDrafts(sheets); void run('drawings', { base: number, sheets }, 'draw'); }}
            onRemoveLast={(id) => { setDrafts(null); if (model.drawings.length) void edit(model.drawings.map((s) => ({ op: 'remove_drawing', id: s.id })), `Removed drawing ${model.drawings.find((s) => s.id === id)?.title ?? id}`); }} />}
          {main === 'parts' && <PartsListView state={state} busy={busy} onSend={(o, m) => void edit(o, m)} />}
          {main === 'calculations' && <CalculationsView state={state} busy={busy} onSend={(o, m) => void edit(o, m)} onAsk={ask} />}
        </section>
      )}
      {main === 'model' && side && <aside className="st-left" aria-label="Design">
        {!byHand && failing.length > 0 && <section>
          <h2>{failing.length === 1 ? 'One step does not work' : `${failing.length} steps do not work`}</h2>
          {failing.map((f) => <p key={f.id} className="st-alert">{f.name}: {f.message}</p>)}
          <button className="export-btn" onClick={ask}>Ask the AI to fix it</button>
        </section>}
        {byHand && <section>
          <div className="st-row"><h2>Feature tree</h2><small className="st-muted">{model.features.length || ''}</small></div>
          <ol className="st-tree">
            {model.features.map((f, i) => {
              const now = status(f.id);
              return (
                <li key={f.id} className={`${editing?.feature.id === f.id ? 'open' : ''} ${now?.status ?? ''}`} onMouseEnter={() => setGlow(f.id)} onMouseLeave={() => setGlow(null)}>
                  <button className="st-name" title={now?.message ?? now?.warnings?.join(' ')} onClick={() => setEditing({ feature: f, isNew: false })}><FeatureIcon type={f.type} />{f.name || f.id}<small>{catalog.features[f.type].label}</small></button>
                  <button aria-label={f.suppressed ? 'Turn on' : 'Turn off'} title={f.suppressed ? 'Turn on' : 'Turn off'} disabled={busy} onClick={() => void edit([{ op: 'update_feature', id: f.id, suppressed: !f.suppressed }], `${f.suppressed ? 'Turned on' : 'Turned off'} ${f.name || f.id}`)}>{f.suppressed ? <EyeOff size={13} /> : <Eye size={13} />}</button>
                  <button aria-label="Move up" title="Move up" disabled={busy || !i} onClick={() => void edit([{ op: 'move_feature', id: f.id, after: i > 1 ? model.features[i - 2].id : '' }], `Moved ${f.name || f.id}`)}><ChevronUp size={13} /></button>
                  <button aria-label="Delete" title="Delete" disabled={busy} onClick={() => void edit([{ op: 'remove_feature', id: f.id }], `Deleted ${f.name || f.id}`)}><Trash2 size={13} /></button>
                  {now?.status === 'error' && <p className="st-alert">{now.message}</p>}
                </li>
              );
            })}
          </ol>
          {empty && <p className="st-muted">The steps that build your design appear here.</p>}
        </section>}
        {byHand && <section>
          <div className="st-row"><h2>Parameters</h2><button className="subtle-btn" disabled={busy} onClick={() => { const name = window.prompt('Name of the new parameter, for example wall_thickness'); if (name) void edit([{ op: 'set_parameter', parameter: { name: name.trim(), value: 10 } }], `Added ${name}`); }}>Add</button></div>
          <table className="st-table"><tbody>
            {model.parameters.map((p) => (
              <tr key={p.name} title={p.note}><th scope="row">{p.name}</th>
                <td><input aria-label={p.name} key={show(p.value)} defaultValue={show(p.value)} disabled={busy} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { e.currentTarget.value = show(p.value); e.currentTarget.blur(); } }}
                  onBlur={(e) => { if (e.target.value.trim() && e.target.value !== show(p.value)) void edit([{ op: 'set_parameter', parameter: { name: p.name, value: read(e.target.value) } }], `Changed ${p.name} to ${e.target.value}`); }} /></td>
                <td>{typeof p.value === 'string' ? `= ${round(report?.parameters[p.name])}` : ''}</td></tr>
            ))}
          </tbody></table>
        </section>}
        <section>
          <h2>Parts</h2>
          {report?.instances.map((item) => {
            const settings = model.bodies.find((b) => b.id === item.body);
            return (
              <div key={item.id} className="st-part" title={byHand ? undefined : settings?.material ? catalog.materials[settings.material]?.name : settings?.properties ? 'Own material values' : 'No material yet'}>
                <div className="st-row"><span><i style={{ background: item.color }} />{item.name}</span><small>{round(report.bodies[item.body]?.massKg)} kg</small>
                  <button aria-label={hidden.includes(item.id) ? `Show ${item.name}` : `Hide ${item.name}`} onClick={() => setHidden((now) => (now.includes(item.id) ? now.filter((h) => h !== item.id) : [...now, item.id]))}>{hidden.includes(item.id) ? <EyeOff size={13} /> : <Eye size={13} />}</button></div>
                {byHand && <select aria-label={`Material of ${item.name}`} value={settings?.material ?? ''} disabled={busy} onChange={(e) => void edit([{ op: 'set_body', body: { id: item.body, material: e.target.value || null } }], `Changed material of ${item.name}`)}>
                  <option value="">{settings?.properties ? 'Own values' : 'Choose a material'}</option>{Object.entries(catalog.materials).map(([key, m]) => <option key={key} value={key}>{m.name}</option>)}</select>}
              </div>
            );
          })}
          {byHand && report && report.instances.length > 0 && <p className="st-muted">{catalog.materialNote}</p>}
        </section>
      </aside>}

      {main === 'model' && <section className="st-view" aria-label="3D view">
        <StudioViewer view={shown?.links ?? state.view} study={study?.links?.['study-view.json']} onCloseStudy={() => setStudy(null)} version={`${projectId}`} hidden={hidden} picks={shown ? [] : picks} glow={glow} mode={mode} look={look}
          onClear={() => setPicks([])} onPick={(pick, add) => { if (!shown) setPicks((all) => { const rest = all.filter((p) => !(p.instance === pick.instance && p.target === pick.target && p.index === pick.index)); return add ? (rest.length === all.length ? [...all, pick] : rest) : [pick]; }); }} />
        {empty && !shown && (
          <div className="st-start">
            <h2>Start a design</h2>
            <p>{byHand ? 'Pick a command above, describe it in the chat, or open a file you already have.' : 'Tell the AI what you need in the chat, or open a file you already have.'}</p>
            <div className="st-actions"><button className="primary-btn" onClick={ask}>Describe it</button><button className="export-btn" onClick={() => { setEditing(null); setTab('files'); }}>Open a file</button></div>
          </div>
        )}
        {!study && !empty && <div className="st-pick" role="group" aria-label="What a click selects">{(['face', 'edge'] as const).map((m) => <button key={m} aria-pressed={mode === m} onClick={() => setMode(m)}>{m === 'face' ? 'Faces' : 'Edges'}</button>)}</div>}
        {!empty && <div className="st-views" role="group" aria-label="View direction">{(Object.keys(VIEWS) as ViewName[]).map((name) => <button key={name} onClick={() => setLook({ name, turn: look.turn + 1 })}>{VIEWS[name].label}</button>)}</div>}
        {picks.length > 0 && !study && !shown && (
          <div className="st-picked">{picks.length === 1 ? picks[0].label : `${picks.length} selected`}
            {!byHand && <button className="subtle-btn" onClick={ask}>Tell the AI what to change here</button>}
            {byHand && picks.length === 1 && model.features.some((f) => f.id === picks[0].feature) && <button className="subtle-btn" onClick={() => setEditing({ isNew: false, feature: model.features.find((f) => f.id === picks[0].feature)! })}>Edit {model.features.find((f) => f.id === picks[0].feature)!.name || picks[0].feature}</button>}
            <small>Shift + click selects more</small></div>
        )}
        {shown && (
          <div className="st-preview"><h3>Preview. Nothing is saved yet.</h3>
            {shown.result?.changes ? <ChangeList changes={shown.result.changes} /> : <p>First version of this design.</p>}
            {shown.result?.report?.features.filter((f) => f.status === 'error').map((f) => <p key={f.id} className="st-alert">{f.name}: {f.message}</p>)}
            <div className="st-actions"><button className="export-btn" onClick={() => setPreview(null)}>Discard</button><button className="primary-btn" disabled={busy} onClick={() => void edit(preview!.operations, preview!.message)}>Apply</button></div></div>
        )}
      </section>}

      <aside className="st-right" aria-label="Tools">
        {editing ? (
          <FeatureForm key={editing.feature.id} initial={editing.feature} isNew={editing.isNew} model={model} catalog={catalog} picks={picks} files={state.files} busy={busy} onSend={edit} onClose={() => setEditing(null)} />
        ) : (
          <>
            <div className="st-tabs" role="tablist">{(Object.keys(TABS) as (keyof typeof TABS)[]).map((key) => <button key={key} role="tab" aria-selected={tab === key} onClick={() => openTab(key)}>{TABS[key]}</button>)}</div>
            <div className="st-panel" role="tabpanel">
              {tab === 'chat' && <ChatPanel state={state} picks={picks} busy={busy} used={used} working={job?.kind === 'chat' ? job.progress || 'Thinking' : ''} onSend={(message) => { setState({ ...state, messages: [...state.messages, { id: -1, role: 'user', content: message }] }); void run('chat', { base: number, message, selection: picks.map(({ instance, body, target, feature, ref }) => ({ instance, body, target, feature, ref })) }, 'chat').then((ok) => { if (!ok) void load(); }); }} />}
              {tab === 'checks' && <ChecksPanel model={model} report={report} busy={busy} byHand={byHand} onSend={edit} />}
              {tab === 'study' && <StudyPanel state={state} picks={picks} busy={busy} onSend={edit} onRun={(id) => void run('simulate', { base: number, study: id }, 'simulate')}
                onView={(item) => void api<Job>(`${base}/jobs/${item.id}`).then((j) => { setMain('model'); setStudy(j); }, (e: Error) => setNotice(e.message))} />}
              {tab === 'files' && <FilesPanel state={state} catalog={catalog} exports={exported} busy={busy} onUpload={(f) => void upload(f)} onExport={(formats) => void run('exports', { base: number, formats }, 'export')}
                onUse={(file) => void edit([{ op: 'add_feature', feature: { id: freshId('import', model.features.map((f) => f.id)), type: 'import', name: state.files.find((f) => f.stored_name === file)?.name, inputs: { file, operation: 'new' } } }], 'Added an existing design')} />}
              {tab === 'history' && <HistoryPanel state={state} busy={busy} onOpen={(n) => void open(n)} />}
            </div>
          </>
        )}
      </aside>
    </main>
  );
}
