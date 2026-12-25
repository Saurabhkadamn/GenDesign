'use client';
import Link from 'next/link';
import { useRef, useState } from 'react';
import { ArrowUp, LoaderCircle } from 'lucide-react';
import { PRODUCT } from '@/lib/brand';
import { MessageResponse } from '@/components/ai-elements/message';
import { freshId, read, RefPicker, show } from './feature-form';
import { round, type Catalog, type Changes, type Job, type Json, type Model, type Operation, type Pick, type Report, type Status, type StudioState, type Study, type StudyResult, type Support, type Verdict } from './types';

type Send = (operations: Operation[], message: string, preview?: boolean) => void;
const short = (n: number) => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);
const WORD: Record<Status, string> = { passed: 'Pass', failed: 'Fail', not_checked: 'Not checked' };
export const Mark = ({ status }: { status: Status }) => <span className={`st-mark ${status}`}>{WORD[status]}</span>;

export function ChangeList({ changes }: { changes: Changes }) {
  const quiet = !changes.parameters.length && !changes.bodies.length && !changes.checks.length && !changes.features.length && !changes.calculations?.length;
  const name = (n: number | null | undefined) => round(n);
  return (
    <div className="st-changes">
      {changes.newProblems.map((p) => {
        const check = changes.checks.find((c) => c.id === p.id);
        return <p key={p.id} className="st-alert">This breaks “{p.name}”{check?.actualAfter !== undefined && `: ${name(check.actualBefore)} → ${name(check.actualAfter)}, limit ${name(check.limit)}`}</p>;
      })}
      {changes.newClashes.map((c) => <p key={c.a + c.b} className="st-alert">{c.names?.[0] ?? c.a} now cuts into {c.names?.[1] ?? c.b} by {name(c.volumeMm3)} mm³</p>)}
      <ul>
        {changes.parameters.map((p) => <li key={p.name}>{p.name}: {name(p.before)} → {name(p.after)}</li>)}
        {changes.features.map((f) => <li key={f.id}>{f.id}: {f.after === null ? 'removed' : f.before === null ? 'added' : f.after === 'error' ? `failing. ${f.message ?? ''}` : f.after}</li>)}
        {changes.bodies.map((b) => <li key={b.id}>{b.id}: {b.sizeAfter ? `${b.sizeBefore ? `${b.sizeBefore.map((s) => round(s)).join(' × ')} → ` : ''}${b.sizeAfter.map((s) => round(s)).join(' × ')} mm` : 'removed'}
          {b.massKgAfter != null && `, ${b.massKgBefore != null ? `${name(b.massKgBefore)} → ` : ''}${name(b.massKgAfter)} kg`}</li>)}
        {changes.checks.filter((c) => !changes.newProblems.some((p) => p.id === c.id)).map((c) => <li key={c.id}>{c.name}: {c.after === null ? 'removed' : `${WORD[c.after as Status]}${c.actualAfter !== undefined ? ` (${name(c.actualAfter)})` : ''}`}</li>)}
      </ul>
      {changes.calculations && changes.calculations.length > 0 && <ul>{changes.calculations.map((c) => <li key={c.id + c.name}>{c.title}, {c.name}: {name(c.before)} → {name(c.after)} {c.unit}</li>)}</ul>}
      {quiet && <p className="st-muted">No measurable change.</p>}
    </div>
  );
}

const IDEAS = ['Bearing housing for a 40 mm shaft with a bolted cover', 'Sheet metal enclosure 300 × 200 × 80 mm with vents', 'Two-stage gearbox layout, ratio 12 to 1'];

export function ChatPanel({ state, picks, busy, used, working, onSend }: { state: StudioState; picks: Pick[]; busy: boolean; used?: NonNullable<Job['result']>['usage']; working: string; onSend: (text: string) => void }) {
  const [text, setText] = useState('');
  const send = () => {
    if (!text.trim() || busy) return;
    onSend(text.trim());
    setText('');
  };
  return (
    <div className="st-chat">
      <div className="st-messages" aria-live="polite">
        {!state.messages.length && <p className="st-muted">Describe the part or machine you want, or click geometry and say what to change. Every change is checked and can be undone.</p>}
        {!state.messages.length && !state.number && <div className="st-ideas">{IDEAS.map((idea) => <button key={idea} onClick={() => setText(idea)}>{idea}</button>)}</div>}
        {state.messages.map((m) => <div key={m.id} className={`st-message ${m.role}`}>{m.role === 'assistant' ? <MessageResponse>{m.content}</MessageResponse> : m.content}</div>)}
        {working && <div className="st-message assistant st-thinking"><LoaderCircle size={14} className="spin" />{working}…</div>}
      </div>
      {!state.aiReady && <p className="st-note" role="status">The AI chat is not connected yet. An administrator adds the model in <Link href="/?settings">Settings</Link>. Everything else works without it.</p>}
      {picks.length > 0 && <p className="st-muted">Sent with your message: {picks.map((p) => p.label).join('; ')}</p>}
      <form onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea rows={3} aria-label="Message" value={text} placeholder={state.number ? 'Make the wall 4 mm and keep the screws long enough' : 'What should it do? Give the sizes you know.'}
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="primary-btn" aria-label="Send" disabled={busy || !text.trim()}><ArrowUp size={16} /></button>
      </form>
      {used && used.input > 0 && <p className="st-used">Last request: {short(used.input)} tokens read, {Math.round((100 * used.cached) / used.input)}% from cache, {short(used.output)} written</p>}
    </div>
  );
}

export function ChecksPanel({ model, report, busy, byHand, onSend }: { model: Model; report: Report | null; busy: boolean; byHand: boolean; onSend: Send }) {
  const [form, setForm] = useState({ name: '', expression: '', source: '' });
  return (
    <div className="st-stack">
      {report && (
        <section className="st-box">
          <div className="st-row"><h3>Parts that cut into each other</h3><Mark status={report.interference.status} /></div>
          {report.interference.message && <p className="st-muted">{report.interference.message}</p>}
          {report.interference.clashes.map((c) => (
            <div key={c.a + c.b} className="st-row"><span>{c.names?.[0] ?? c.a} and {c.names?.[1] ?? c.b}: {round(c.volumeMm3)} mm³{c.allowed && ' (intended)'}</span>
              <button className="subtle-btn" disabled={busy} onClick={() => onSend([{ op: 'allow_overlap', a: c.a, b: c.b, allowed: !c.allowed }], c.allowed ? 'Overlap is no longer intended' : 'Marked an intended overlap')}>{c.allowed ? 'Not intended' : 'This is intended'}</button></div>
          ))}
        </section>
      )}
      {(report?.checks ?? []).map((c) => (
        <section key={c.id} className="st-box">
          <div className="st-row"><h3>{c.name}</h3><Mark status={c.status} /></div>
          <code>{c.expression}</code>
          {c.actual !== undefined && <p>Now {round(c.actual)}, limit {round(c.limit)}</p>}
          {c.message && <p className="st-muted">{c.message}</p>}
          {c.source && <p className="st-muted">Source: {c.source}</p>}
          {byHand && <button className="subtle-btn" disabled={busy} onClick={() => onSend([{ op: 'remove_check', id: c.id }], `Removed check ${c.name}`)}>Remove</button>}
        </section>
      ))}
      {!byHand && <p className="st-muted">{report?.checks.length ? 'To add or change a rule, tell the AI in the chat.' : 'No rules yet. Tell the AI what must stay true, for example “keep it under 2.5 kg”.'}</p>}
      {byHand && <form className="st-form st-box" onSubmit={(e) => {
        e.preventDefault();
        onSend([{ op: 'set_check', check: { id: freshId('check', model.checks.map((c) => c.id)), ...form } }], `Added check ${form.name}`);
        setForm({ name: '', expression: '', source: '' });
      }}>
        <h3>Add a rule that must stay true</h3>
        <label>Name<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label>Rule<input required value={form.expression} placeholder="mass() < 2.5" onChange={(e) => setForm({ ...form, expression: e.target.value })} />
          <small>Use your parameters and volume, area, mass, size_x, gap(a, b), overlap(a, b), calc(calculation, line).</small></label>
        <label>Where it comes from<input value={form.source} placeholder="Customer drawing 12, note 4" onChange={(e) => setForm({ ...form, source: e.target.value })} /></label>
        <button className="primary-btn" disabled={busy}>Add rule</button>
      </form>}
    </div>
  );
}

const KINDS: Record<Study['type'], string> = { static: 'Strength', modal: 'Vibration', buckling: 'Buckling', thermal: 'Heat' };
const FIXTURES: Record<string, string> = { fixed: 'Held completely', slider: 'Can slide, not lift', displacement: 'Moved by a set amount', fixed_temperature: 'Fixed temperature', convection: 'Cooled by air or liquid' };
const LOADS: Record<string, string> = { force: 'Force', moment: 'Turning force', pressure: 'Pressure', gravity: 'Own weight', spin: 'Spinning', temperature: 'Temperature rise', heat: 'Heat input' };
const LIMITS: Record<Study['type'], [string, string][]> = {
  static: [['safetyFactor', 'Safety factor at least'], ['maxMoveMm', 'Movement at most (mm)']], modal: [['minFrequencyHz', 'Lowest frequency at least (Hz)']],
  buckling: [['minBucklingFactor', 'Buckling factor at least']], thermal: [['maxTemperature', 'Temperature at most (°C)']],
};
const VALUE: Record<string, string> = { pressure: 'Pressure (MPa)', gravity: 'Times gravity', spin: 'Speed (rpm)', temperature: 'Rise (°C)', heat: 'Heat (W)', fixed_temperature: 'Temperature (°C)', convection: 'Air temperature (°C)' };
const NEEDS_FACES = (type: string) => !['gravity', 'spin', 'temperature'].includes(type);

function SupportRow({ item, names, picks, part, onChange, onRemove }: { item: Support; names: Record<string, string>; picks: Pick[]; part: (p: Pick[]) => string | undefined; onChange: (s: Support) => void; onRemove: () => void }) {
  const list = (item.vector ?? item.value) as Json[];
  return (
    <fieldset className="st-box">
      <div className="st-row"><strong>{names[item.type]}</strong><button type="button" className="subtle-btn" onClick={onRemove}>Remove</button></div>
      {NEEDS_FACES(item.type) && (
        <RefPicker value={item.faces ?? []} many target="face" picks={picks.filter((p) => !item.part || p.instance === item.part)} onChange={(faces) => onChange({ ...item, faces, part: faces.length ? (item.part ?? part(picks)) : undefined })} />
      )}
      {['force', 'moment', 'displacement'].includes(item.type) && (
        <label>{item.type === 'force' ? 'X, Y, Z in N' : item.type === 'moment' ? 'About X, Y, Z in N·mm' : 'X, Y, Z in mm (empty = free)'}
          <span className="st-triple">{[0, 1, 2].map((i) => (
            <input key={i} aria-label={'XYZ'[i]} value={show(list?.[i])} onChange={(e) => onChange({ ...item, [item.type === 'displacement' ? 'value' : 'vector']: [0, 1, 2].map((n) => (n === i ? e.target.value : (list?.[n] ?? (item.type === 'displacement' ? '' : 0)))) })} />
          ))}</span></label>
      )}
      {VALUE[item.type] && <label>{VALUE[item.type]}<input value={show(item.value as Json)} onChange={(e) => onChange({ ...item, value: e.target.value })} /></label>}
      {item.type === 'convection' && <label>Film coefficient (W/m²K)<input value={show(item.film as Json)} placeholder="10 still air, 50 fan" onChange={(e) => onChange({ ...item, film: e.target.value })} /></label>}
      {['gravity', 'spin'].includes(item.type) && (
        <label>{item.type === 'gravity' ? 'Direction' : 'Axis'}<select value={show(item.direction as Json)} onChange={(e) => onChange({ ...item, direction: e.target.value })}>{['-Z', '+Z', '-X', '+X', '-Y', '+Y'].map((d) => <option key={d}>{d}</option>)}</select></label>
      )}
    </fieldset>
  );
}
const numbers = (item: Support): Support => Object.fromEntries(Object.entries(item).filter(([, v]) => v !== undefined).map(([k, v]) =>
  ['value', 'film'].includes(k) && !Array.isArray(v) ? [k, read(show(v as Json))] : ['value', 'vector'].includes(k) ? [k, (v as Json[]).map((x) => read(show(x)))] : [k, v])) as Support;

function StudyForm({ initial, picks, busy, onSave, onClose }: { initial: Study; picks: Pick[]; busy: boolean; onSave: (s: Study) => void; onClose: () => void }) {
  const [study, setStudy] = useState(initial);
  const thermal = study.type === 'thermal';
  const fixtures = thermal ? ['fixed_temperature', 'convection'] : ['fixed', 'slider', 'displacement'];
  const loads = thermal ? ['heat'] : study.type === 'modal' ? [] : ['force', 'moment', 'pressure', 'gravity', 'spin', 'temperature'];
  const part = (list: Pick[]) => list.find((p) => p.target === 'face')?.instance;
  const section = (key: 'fixtures' | 'loads', kinds: string[], names: Record<string, string>, title: string) => kinds.length > 0 && (
    <div className="st-stack">
      <h4>{title}</h4>
      {(study[key] ?? []).map((item, i) => (
        <SupportRow key={i} item={item} names={names} picks={picks} part={part} onChange={(v) => setStudy({ ...study, [key]: study[key]!.map((x, n) => (n === i ? v : x)) })}
          onRemove={() => setStudy({ ...study, [key]: study[key]!.filter((_, n) => n !== i) })} />
      ))}
      <select aria-label={`Add: ${title}`} value="" onChange={(e) => {
        const type = e.target.value, chosen = picks.filter((p) => p.target === 'face' && p.instance === part(picks));
        setStudy({ ...study, [key]: [...(study[key] ?? []), { type, ...(NEEDS_FACES(type) && chosen.length ? { part: part(picks), faces: chosen.map((p) => p.ref) } : {}), ...(type === 'gravity' ? { direction: '-Z', value: 1 } : type === 'spin' ? { direction: '+Z' } : {}) }] });
      }}><option value="">Add…</option>{kinds.map((k) => <option key={k} value={k}>{names[k]}</option>)}</select>
    </div>
  );
  return (
    <form className="st-form" onSubmit={(e) => { e.preventDefault(); onSave({ ...study, fixtures: (study.fixtures ?? []).map(numbers), loads: (study.loads ?? []).map(numbers), limits: Object.fromEntries(Object.entries(study.limits ?? {}).filter(([, v]) => show(v) !== '').map(([k, v]) => [k, read(show(v))])) }); }}>
      <div className="st-row"><h3>{KINDS[study.type]} study</h3><button type="button" className="subtle-btn" onClick={onClose}>Close</button></div>
      <label>Name<input value={study.name ?? ''} onChange={(e) => setStudy({ ...study, name: e.target.value })} /></label>
      <label>Detail<select value={study.quality ?? 'normal'} onChange={(e) => setStudy({ ...study, quality: e.target.value })}><option value="fast">Fast</option><option value="normal">Normal</option><option value="fine">Fine</option></select></label>
      {section('fixtures', fixtures, FIXTURES, thermal ? 'Known temperatures and cooling' : 'How it is held')}
      {section('loads', loads, LOADS, thermal ? 'Heat going in' : 'Loads')}
      <h4>What it must meet</h4>
      {LIMITS[study.type].map(([key, label]) => <label key={key}>{label}<input value={show(study.limits?.[key])} onChange={(e) => setStudy({ ...study, limits: { ...study.limits, [key]: e.target.value } })} /></label>)}
      <button className="primary-btn" disabled={busy}>Save study</button>
    </form>
  );
}

function StudyReport({ study, old, onView }: { study: StudyResult; old: boolean; onView: () => void }) {
  const r = study.results as Record<string, number & number[]>;
  return (
    <div className="st-stack">
      {old && <p className="st-alert">The design changed after this study. Run it again.</p>}
      <dl className="st-facts">
        {r.maxStressMPa !== undefined && <><dt>Highest stress</dt><dd>{round(r.maxStressMPa)} MPa</dd><dt>Safety factor</dt><dd>{round(r.safetyFactor, 3)}</dd><dt>Largest movement</dt><dd>{round(r.maxMoveMm)} mm</dd></>}
        {r.frequenciesHz && <><dt>Frequencies</dt><dd>{(r.frequenciesHz as number[]).map((f) => round(f)).join(', ')} Hz</dd></>}
        {r.factors && <><dt>Buckles at</dt><dd>{(r.factors as number[]).map((f) => round(f)).join(', ')} × the load</dd></>}
        {r.maxTemperature !== undefined && <><dt>Temperature</dt><dd>{round(r.minTemperature)} to {round(r.maxTemperature)} °C</dd></>}
        <dt>Settled when refined</dt><dd>{Object.entries(study.reliable).map(([k, ok]) => `${k}: ${ok ? 'yes' : 'no'}`).join(', ')}</dd>
      </dl>
      {study.limits.map((l) => <div key={l.name} className="st-row"><span>{l.name}: {round(l.actual)} {l.unit} ({l.rule === '>=' ? 'at least' : 'at most'} {round(l.limit)}){l.message && `. ${l.message}`}</span><Mark status={l.status} /></div>)}
      {study.warnings.map((w) => <p key={w} className="st-alert">{w}</p>)}
      <button className="export-btn" onClick={onView}>Show on the part</button>
      <details><summary>What this study assumes</summary><ul>{study.assumptions.map((a) => <li key={a}>{a}</li>)}<li>{study.solver.cells.toLocaleString('en')} cells of {round(study.solver.cellMm, 3)} mm</li></ul></details>
    </div>
  );
}

export function StudyPanel({ state, picks, busy, onSend, onRun, onView }: { state: StudioState; picks: Pick[]; busy: boolean; onSend: Send; onRun: (id: string) => void; onView: (job: Job) => void }) {
  const [editing, setEditing] = useState<Study | null>(null);
  if (editing) return <StudyForm key={editing.id} initial={editing} picks={picks} busy={busy} onClose={() => setEditing(null)} onSave={(s) => { onSend([{ op: 'set_study', study: s }], `Saved study ${s.name || KINDS[s.type]}`); setEditing(null); }} />;
  return (
    <div className="st-stack">
      {state.model.studies.map((study) => {
        const job = state.studies.find((j) => j.request.study === study.id), result = job?.result?.study;
        return (
          <section key={study.id} className="st-box">
            <div className="st-row"><h3>{study.name || KINDS[study.type]}</h3>{result && result.limits.length > 0 && <Mark status={result.status} />}</div>
            {result && <StudyReport study={result} old={job!.base_number !== state.number} onView={() => onView(job!)} />}
            <div className="st-actions">
              <button className="subtle-btn" disabled={busy} onClick={() => onSend([{ op: 'remove_study', id: study.id }], 'Removed a study')}>Remove</button>
              <button className="export-btn" onClick={() => setEditing(study)}>Edit</button>
              <button className="primary-btn" disabled={busy} onClick={() => onRun(study.id)}>Run</button>
            </div>
          </section>
        );
      })}
      <h3>New simulation (FEA)</h3>
      {!state.model.features.length ? <p className="st-muted">Add a part first. Then you can test its strength, vibration, buckling and heat here.</p>
        : !state.report?.ok ? <p className="st-alert">One step of the design does not work. Fix it first.</p>
        : !state.model.studies.length && <ol className="st-steps"><li>Give the part a material: tell the AI, or choose it with Edit by hand.</li><li>Pick a study below. Click a face, then say how it is held and what pushes on it.</li><li>Save the study, then press Run.</li></ol>}
      <div className="st-actions st-wrap">{(Object.keys(KINDS) as Study['type'][]).map((type) => <button key={type} className="export-btn" disabled={!state.report?.ok} onClick={() => setEditing({ id: freshId(type, state.model.studies.map((s) => s.id)), type, name: `${KINDS[type]} study` })}>{KINDS[type]}</button>)}</div>
      <p className="st-muted">These studies help you compare designs early. They do not replace approval by a qualified engineer.</p>
    </div>
  );
}

export function FilesPanel({ state, catalog, exports, busy, onUpload, onUse, onExport }: {
  state: StudioState; catalog: Catalog; exports: Job | null; busy: boolean; onUpload: (file: File) => void; onUse: (stored: string) => void; onExport: (formats: string[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [formats, setFormats] = useState(['step']);
  const label: Record<string, string> = { step: 'STEP', step242: 'STEP AP242', iges: 'IGES', brep: 'BREP', stl: 'STL', '3mf': '3MF', obj: 'OBJ', glb: 'GLB', flat_dxf: 'Flat pattern DXF', views_dxf: '2D views DXF' };
  return (
    <div className="st-stack">
      <section className="st-box">
        <h3>Start from an existing design</h3>
        <p className="st-muted">3D: STEP, IGES, BREP, STL, OBJ, PLY, OFF, 3MF, GLB. 2D: DXF, PDF, pictures. Written brief: TXT, MD. From SOLIDWORKS, CATIA, Inventor or NX, save as STEP first.</p>
        <input ref={input} type="file" hidden accept={catalog.opens.join(',')} onChange={(e) => { const file = e.target.files?.[0]; if (file) onUpload(file); e.target.value = ''; }} />
        <button className="primary-btn" disabled={busy} onClick={() => input.current?.click()}>Upload a file</button>
        {state.files.map((f) => (
          <div key={f.id} className="st-row"><span>{f.name}<br /><small className="st-muted">{!f.summary ? 'Not read yet' : f.summary.usable ? `${f.summary.kind === 'text' ? 'Text the AI can read' : f.summary.kind}${Array.isArray(f.summary.solids) ? `, ${f.summary.solids.length} solid${f.summary.solids.length === 1 ? '' : 's'}` : ''}` : String(f.summary.message ?? f.summary.advice ?? 'Nothing usable was found')}</small></span>
            {f.summary?.usable === true && ['solid', 'mesh'].includes(String(f.summary.kind)) && <button className="export-btn" disabled={busy} onClick={() => onUse(f.stored_name)}>Add to design</button>}</div>
        ))}
      </section>
      <section className="st-box">
        <h3>Export</h3>
        <div className="st-grid">{catalog.exports.map((f) => <label key={f} className="st-check"><input type="checkbox" checked={formats.includes(f)} onChange={(e) => setFormats(e.target.checked ? [...formats, f] : formats.filter((x) => x !== f))} /><span>{label[f] ?? f}</span></label>)}</div>
        <button className="primary-btn" disabled={busy || !formats.length || !state.report?.ok} onClick={() => onExport(formats)}>Make files</button>
        {exports?.result?.exports?.map((e) => e.name
          ? <div key={e.name} className="st-row"><a href={exports.links?.[e.name]}>{e.name}</a><Mark status={e.ok ? 'passed' : 'failed'} /></div>
          : <div key={e.format} className="st-row"><span>{label[e.format] ?? e.format}<br /><small className="st-muted">{e.note}</small></span><Mark status="failed" /></div>)}
        {exports && <p className="st-muted">“Pass” means {PRODUCT} opened the finished file again and its size matched the design.</p>}
      </section>
    </div>
  );
}

function VerdictNote({ verdict }: { verdict: Verdict }) {
  const points = [...verdict.open, ...verdict.notes];
  return (
    <>
      {!verdict.opened && <p className="st-draft"><strong>Draft.</strong> {verdict.why.length ? `Not opened by itself: ${verdict.why.join(' ')}` : 'Kept from the middle of a chat.'}</p>}
      {verdict.opened && !points.length && <small className="st-muted">All checks of this version passed.</small>}
      {points.length > 0 && <details><summary>{points.length === 1 ? '1 point to look at' : `${points.length} points to look at`}</summary><ul className="st-points">{points.map((p) => <li key={p}>{p}</li>)}</ul></details>}
    </>
  );
}

export function HistoryPanel({ state, busy, onOpen }: { state: StudioState; busy: boolean; onOpen: (n: number) => void }) {
  return (
    <div className="st-stack">
      {state.history.map((h) => (
        <section key={h.number} className={`st-box ${h.number === state.number ? 'st-current' : ''}`}>
          <div className="st-row"><h3>Version {h.number}</h3><small className="st-muted">{h.author === 'assistant' ? 'AI' : 'You'}, {new Date(h.created_at).toLocaleString()}</small></div>
          <p>{h.message}</p>
          {h.verdict && <VerdictNote verdict={h.verdict} />}
          {h.changes && <details><summary>What changed</summary><ChangeList changes={h.changes} /></details>}
          {h.number === state.number ? <small>Open now</small> : <button className="subtle-btn" disabled={busy} onClick={() => onOpen(h.number)}>Open this version</button>}
        </section>
      ))}
      {!state.history.length && <p className="st-muted">Every change will appear here. You can go back to any version.</p>}
    </div>
  );
}
