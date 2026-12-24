'use client';
import { useEffect, useState } from 'react';
import { ArrowDownToLine, ZoomIn, ZoomOut } from 'lucide-react';
import type { DimensionSpec, DrawingSheetSpec, FeatureControlFrame } from '@forma/core';
import { freshId } from './feature-form';
import { round, type Ref, type StudioState } from './types';

type DrawingView = DrawingSheetSpec['views'][number];
type FaceRef = { kind: 'plane' | 'cylinder'; part: string; ref: Ref };
type Dimension = Omit<DimensionSpec, 'reference' | 'secondReference'> & { reference: FaceRef | null; secondReference: FaceRef | null };
type Control = Omit<FeatureControlFrame, 'reference'> & { reference: FaceRef };
export type SheetSpec = Omit<DrawingSheetSpec, 'componentId' | 'dimensions' | 'datums' | 'controls'> & {
  componentId: string | null; dimensions: Dimension[]; datums: (Omit<DrawingSheetSpec['datums'][number], 'reference'> & { reference: FaceRef })[]; controls: Control[];
};
type Primitive = {
  type: string; x: number; y: number; x1: number; y1: number; x2: number; y2: number; width: number; height: number; cx: number; cy: number; radius: number;
  points?: number[][]; dash?: boolean; outline?: boolean; text?: string; fontSize?: number; anchor?: 'start' | 'middle' | 'end';
};
type Face = FaceRef & { id: string; feature: string | null; radiusMm: number | null; center: number[] };
type Drawn = { id: string; title: string; widthMm: number; heightMm: number; scale: number; primitives: Primitive[]; features: Face[]; issues: { id: string; message: string }[] };

const VIEWS = { front: 'Front', top: 'Top', right: 'Right', isometric: '3D view' } as const;
const KINDS: Record<Dimension['kind'], string> = { extent: 'Overall size', diameter: 'Diameter', radius: 'Radius', distance: 'Distance between two faces', angle: 'Angle between two faces' };
const CONTROLS: Record<Control['characteristic'], string> = {
  position: 'Position', flatness: 'Flatness', straightness: 'Straightness', circularity: 'Circularity', cylindricity: 'Cylindricity', parallelism: 'Parallelism',
  perpendicularity: 'Perpendicularity', angularity: 'Angularity', profile_surface: 'Profile of a surface', profile_line: 'Profile of a line', circular_runout: 'Circular runout', total_runout: 'Total runout',
};
const FORM = ['flatness', 'straightness', 'circularity', 'cylindricity'];
const view = (kind: DrawingView['kind'], id: string = kind): DrawingView => ({ id, kind, sectionAxis: 'Y', sectionOffsetMm: 0, hiddenLines: kind !== 'section' });
const saved = ({ kind, part, ref }: Face): FaceRef => ({ kind, part, ref });

function newSheet(id: string, componentId: string | null, title: string): SheetSpec {
  return {
    id, componentId, title: title.slice(0, 160), paper: 'A3', projection: 'third_angle', standard: 'ISO', scale: null, autoDimensions: Boolean(componentId), includeBom: !componentId,
    views: (Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((kind) => view(kind)), dimensions: [], datums: [], controls: [], notes: [],
  };
}

function Paper({ sheet, zoom }: { sheet: Drawn; zoom: number }) {
  return (
    <svg className="sh-paper" style={{ width: `${zoom * 100}%` }} viewBox={`0 0 ${sheet.widthMm} ${sheet.heightMm}`} role="img" aria-label={`Drawing: ${sheet.title}`}>
      <rect width={sheet.widthMm} height={sheet.heightMm} fill="white" />
      <g stroke="#1a2028" strokeWidth={0.25} fill="none">
        {sheet.primitives.map((p, i) => {
          const dash = p.dash ? '2 1' : undefined, wide = p.outline ? 0.5 : undefined;
          if (p.type === 'line') return <line key={i} x1={p.x1} y1={p.y1} x2={p.x2} y2={p.y2} strokeDasharray={dash} />;
          if (p.type === 'rect') return <rect key={i} x={p.x} y={p.y} width={p.width} height={p.height} />;
          if (p.type === 'circle') return <circle key={i} cx={p.cx} cy={p.cy} r={p.radius} strokeWidth={wide} strokeDasharray={dash} />;
          if (p.type === 'polyline') return <polyline key={i} points={p.points?.map(([x, y]) => `${x},${y}`).join(' ')} strokeWidth={wide} strokeDasharray={dash} />;
          if (p.type === 'text') return <text key={i} x={p.x} y={p.y} fontSize={p.fontSize} textAnchor={p.anchor} fontFamily="DejaVu Sans, sans-serif" stroke="none" fill="#1a2028">{p.text}</text>;
          return null;
        })}
      </g>
    </svg>
  );
}

const Num = ({ label, value, onChange, ...rest }: { label: string; value: number | string | null; onChange: (v: string) => void; placeholder?: string; min?: number; max?: number; step?: number }) => (
  <label>{label}<input type="number" step="any" {...rest} value={value ?? ''} onChange={(e) => onChange(e.target.value)} /></label>
);

function FaceSelect({ label, faces, names, value, onChange }: { label: string; faces: Face[]; names: Record<string, string>; value: string; onChange: (id: string) => void }) {
  return (
    <label>{label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {faces.map((f) => <option key={f.id} value={f.id}>{f.kind === 'cylinder' ? `Round Ø${round(2 * (f.radiusMm ?? 0))}` : 'Flat'}, {names[f.feature ?? ''] ?? f.feature ?? f.part}, at {f.center.map((n) => round(n, 3)).join(' / ')}</option>)}
      </select>
    </label>
  );
}

/** What the sheet shows: its paper, views, dimensions, tolerances and notes. */
function Inspector({ sheet, drawn, names, onChange }: { sheet: SheetSpec; drawn?: Drawn; names: Record<string, string>; onChange: (change: Partial<SheetSpec>) => void }) {
  const [form, setForm] = useState({ view: 'top', kind: 'extent' as Dimension['kind'], axis: 'X' as 'X' | 'Y' | 'Z', face: '', second: '', upper: '', lower: '', basic: false,
    label: 'A', control: 'position' as Control['characteristic'], tolerance: '0.1', datums: '', material: 'none' as Control['materialCondition'] });
  const set = (change: Partial<typeof form>) => setForm({ ...form, ...change });
  const faces = drawn?.features ?? [], face = faces.find((f) => f.id === form.face), second = faces.find((f) => f.id === form.second);
  const flat = sheet.views.filter((v) => v.kind !== 'isometric'), viewId = flat.some((v) => v.id === form.view) ? form.view : (flat[0]?.id ?? '');
  const two = form.kind === 'distance' || form.kind === 'angle', round_ = form.kind === 'diameter' || form.kind === 'radius';
  const ready = Boolean(viewId) && (form.kind === 'extent' || (face && (!round_ || face.kind === 'cylinder') && (!two || (second && second.id !== face.id)))) && (form.upper === '') === (form.lower === '');
  const label = (id: string) => { const v = sheet.views.find((x) => x.id === id); return !v ? id : v.kind === 'section' ? `Section ${v.sectionAxis}` : VIEWS[v.kind]; };
  const offsets = (value: [number, number], what: string, change: (v: [number, number]) => void) => [0, 1].map((i) => (
    <input key={i} type="number" min={-60} max={60} aria-label={`Move ${what} ${i ? 'down' : 'right'}`} title={`Move ${i ? 'down' : 'right'} on the sheet, mm`} value={value[i]} onChange={(e) => change(value.map((n, k) => (k === i ? Number(e.target.value) : n)) as [number, number])} />
  ));
  return (
    <aside className="sh-inspector" aria-label="Sheet settings">
      <label>Title<input value={sheet.title} maxLength={160} onChange={(e) => onChange({ title: e.target.value })} /></label>
      <div className="sh-pair">
        <label>Paper<select value={sheet.paper} onChange={(e) => onChange({ paper: e.target.value as SheetSpec['paper'] })}><option>A3</option><option>A4</option></select></label>
        <Num label="Scale" value={sheet.scale} placeholder="Fits the sheet" min={0.001} onChange={(v) => onChange({ scale: v ? Number(v) : null })} />
      </div>
      <div className="sh-pair">
        <label>Projection<select value={sheet.projection} onChange={(e) => onChange({ projection: e.target.value as SheetSpec['projection'] })}><option value="first_angle">First angle</option><option value="third_angle">Third angle</option></select></label>
        <label>Standard<select value={sheet.standard} onChange={(e) => onChange({ standard: e.target.value as SheetSpec['standard'] })}><option>ISO</option><option>ASME</option></select></label>
      </div>
      <label className="st-check"><input type="checkbox" checked={sheet.autoDimensions} onChange={(e) => onChange({ autoDimensions: e.target.checked })} /><span>Add the main dimensions for me</span></label>
      {!sheet.componentId && <label className="st-check"><input type="checkbox" checked={sheet.includeBom} onChange={(e) => onChange({ includeBom: e.target.checked })} /><span>Show the parts list</span></label>}

      <details>
        <summary>Views</summary>
        {(Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((kind) => {
          const on = sheet.views.some((v) => v.kind === kind);
          return <label key={kind} className="st-check"><input type="checkbox" checked={on} disabled={on && sheet.views.length === 1} onChange={() => onChange({ views: on ? sheet.views.filter((v) => v.kind !== kind) : [...sheet.views, view(kind)] })} /><span>{VIEWS[kind]}</span></label>;
        })}
        {sheet.views.filter((v) => v.kind === 'section').map((v) => {
          const change = (next: Partial<DrawingView>) => onChange({ views: sheet.views.map((x) => (x.id === v.id ? { ...x, ...next } : x)) });
          return (
            <div key={v.id} className="sh-row"><span>Cut across</span>
              <select aria-label="Cut across" value={v.sectionAxis} onChange={(e) => change({ sectionAxis: e.target.value as 'X' | 'Y' | 'Z' })}><option>X</option><option>Y</option><option>Z</option></select>
              <span>at</span><input type="number" aria-label="Position of the cut, mm" value={v.sectionOffsetMm} onChange={(e) => change({ sectionOffsetMm: Number(e.target.value) })} />
              <button className="subtle-btn" onClick={() => onChange({ views: sheet.views.filter((x) => x.id !== v.id) })}>Remove</button></div>
          );
        })}
        <button className="export-btn" disabled={sheet.views.length >= 8} onClick={() => onChange({ views: [...sheet.views, view('section', freshId('section', sheet.views.map((v) => v.id)))] })}>Add a section view</button>
      </details>

      <details open>
        <summary>Dimensions and tolerances</summary>
        {!faces.length && <p className="st-muted">Draw the sheet first. Then you can choose holes and faces here.</p>}
        <label>View<select value={viewId} onChange={(e) => set({ view: e.target.value })}>{flat.map((v) => <option key={v.id} value={v.id}>{label(v.id)}</option>)}</select></label>
        <label>Dimension<select value={form.kind} onChange={(e) => set({ kind: e.target.value as Dimension['kind'] })}>{Object.entries(KINDS).map(([k, name]) => <option key={k} value={k}>{name}</option>)}</select></label>
        {(form.kind === 'extent' || form.kind === 'distance') && <label>Direction<select value={form.axis} onChange={(e) => set({ axis: e.target.value as 'X' | 'Y' | 'Z' })}><option>X</option><option>Y</option><option>Z</option></select></label>}
        {form.kind !== 'extent' && <FaceSelect label="Hole or face" faces={round_ ? faces.filter((f) => f.kind === 'cylinder') : form.kind === 'angle' ? faces.filter((f) => f.kind === 'plane') : faces} names={names} value={form.face} onChange={(id) => set({ face: id })} />}
        {two && <FaceSelect label="Second hole or face" faces={form.kind === 'angle' ? faces.filter((f) => f.kind === 'plane') : faces} names={names} value={form.second} onChange={(id) => set({ second: id })} />}
        <div className="sh-pair"><Num label="Tolerance +" value={form.upper} min={0} placeholder="none" onChange={(v) => set({ upper: v, basic: false })} /><Num label="Tolerance −" value={form.lower} min={0} placeholder="none" onChange={(v) => set({ lower: v, basic: false })} /></div>
        <label className="st-check"><input type="checkbox" checked={form.basic} onChange={(e) => set({ basic: e.target.checked, upper: '', lower: '' })} /><span>Basic (exact) dimension</span></label>
        <button className="export-btn" disabled={!ready} onClick={() => onChange({ dimensions: [...sheet.dimensions, {
          id: freshId('dim', sheet.dimensions.map((d) => d.id)), viewId, kind: form.kind, axis: form.axis, reference: form.kind === 'extent' ? null : saved(face!), secondReference: two ? saved(second!) : null,
          upperTolerance: form.upper === '' ? null : Number(form.upper), lowerTolerance: form.lower === '' ? null : Number(form.lower), basic: form.basic, offsetMm: 10 }] })}>Add dimension</button>
        {sheet.dimensions.map((d) => (
          <div key={d.id} className="sh-row"><span>{KINDS[d.kind].split(' between')[0]}, {label(d.viewId)}{d.upperTolerance != null && ` +${d.upperTolerance}/−${d.lowerTolerance}`}{d.basic && ', basic'}</span>
            <input type="number" min={5} max={60} aria-label={`Distance of ${d.id} from the part`} title="Distance from the part, mm on the sheet" value={d.offsetMm} onChange={(e) => onChange({ dimensions: sheet.dimensions.map((x) => (x.id === d.id ? { ...x, offsetMm: Number(e.target.value) } : x)) })} />
            <button className="subtle-btn" onClick={() => onChange({ dimensions: sheet.dimensions.filter((x) => x.id !== d.id) })}>Remove</button></div>
        ))}
      </details>

      <details>
        <summary>Datums and GD&amp;T</summary>
        <FaceSelect label="Hole or face" faces={faces} names={names} value={form.face} onChange={(id) => set({ face: id })} />
        <div className="sh-row"><span>Datum</span><input aria-label="Datum letter" value={form.label} maxLength={2} onChange={(e) => set({ label: e.target.value.toUpperCase() })} />
          <button className="export-btn" disabled={!face || !viewId || !/^[A-Z]{1,2}$/.test(form.label) || sheet.datums.some((d) => d.label === form.label)} onClick={() => onChange({ datums: [...sheet.datums, { label: form.label, viewId, reference: saved(face!), offset: [-14, 12] }] })}>Add datum</button></div>
        {sheet.datums.map((d) => (
          <div key={d.label} className="sh-row"><span>Datum {d.label}</span>{offsets(d.offset as [number, number], `datum ${d.label}`, (offset) => onChange({ datums: sheet.datums.map((x) => (x.label === d.label ? { ...x, offset } : x)) }))}
            <button className="subtle-btn" onClick={() => onChange({ datums: sheet.datums.filter((x) => x.label !== d.label) })}>Remove</button></div>
        ))}
        <label>Control<select value={form.control} onChange={(e) => set({ control: e.target.value as Control['characteristic'] })}>{Object.entries(CONTROLS).map(([k, name]) => <option key={k} value={k}>{name}</option>)}</select></label>
        <div className="sh-pair"><Num label="Tolerance (mm)" value={form.tolerance} min={0} onChange={(v) => set({ tolerance: v })} />
          {!FORM.includes(form.control) && <label>Datums, in order<input value={form.datums} placeholder="A, B, C" onChange={(e) => set({ datums: e.target.value.toUpperCase() })} /></label>}</div>
        {form.control === 'position' && face?.kind === 'cylinder' && <label>Material condition<select value={form.material} onChange={(e) => set({ material: e.target.value as Control['materialCondition'] })}><option value="none">None</option><option value="MMC">Maximum material (MMC)</option><option value="LMC">Least material (LMC)</option></select></label>}
        <button className="export-btn" disabled={!face || !viewId || !(Number(form.tolerance) > 0)} onClick={() => {
          const hole = form.control === 'position' && face!.kind === 'cylinder';
          onChange({ controls: [...sheet.controls, { id: freshId('control', sheet.controls.map((c) => c.id)), viewId, characteristic: form.control, reference: saved(face!), toleranceMm: Number(form.tolerance),
            datums: FORM.includes(form.control) ? [] : form.datums.split(',').map((d) => d.trim()).filter(Boolean), zone: hole ? 'diameter' : 'linear', materialCondition: hole ? form.material : 'none', offset: [12, -12] }] });
        }}>Add control</button>
        {sheet.controls.map((c) => (
          <div key={c.id} className="sh-row"><span>{CONTROLS[c.characteristic]} {c.toleranceMm} {c.datums.join(' ')}</span>{offsets(c.offset as [number, number], CONTROLS[c.characteristic], (offset) => onChange({ controls: sheet.controls.map((x) => (x.id === c.id ? { ...x, offset } : x)) }))}
            <button className="subtle-btn" onClick={() => onChange({ controls: sheet.controls.filter((x) => x.id !== c.id) })}>Remove</button></div>
        ))}
      </details>
      <label>Notes<textarea rows={3} value={sheet.notes.join('\n')} placeholder="Finish, heat treatment, general tolerance" onChange={(e) => onChange({ notes: e.target.value.split('\n') })} /></label>
    </aside>
  );
}

export function SheetsView({ state, drafts, busy, byHand, onDrafts, onDraw, onRemoveLast }: { state: StudioState; drafts: SheetSpec[] | null; busy: boolean; byHand: boolean; onDrafts: (sheets: SheetSpec[] | null) => void; onDraw: (sheets: SheetSpec[]) => void; onRemoveLast: (id: string) => void }) {
  const { model, report } = state, sheets = drafts ?? model.drawings;
  const [chosen, setChosen] = useState('');
  const [zoom, setZoom] = useState(1);
  const [drawing, setDrawing] = useState<{ number: number; sheets: Drawn[] } | null>(null);
  const [problem, setProblem] = useState('');
  const url = state.view['drawings.json'], number = state.number;
  useEffect(() => {
    if (!url) return;
    let active = true;
    fetch(url).then((r) => (r.ok ? r.json() : Promise.reject(new Error()))).then((d: { sheets: Drawn[] }) => active && setDrawing({ number, sheets: d.sheets }))
      .catch(() => active && setProblem('The drawing could not be loaded. Reload the page.'));
    return () => { active = false; };
    // The link is renewed often; the sheets change only with the version.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [number, Boolean(url)]);

  const sheet = sheets.find((s) => s.id === chosen) ?? sheets[sheets.length - 1];
  const current = drawing?.number === number && url ? drawing.sheets : null, drawn = current?.find((s) => s.id === sheet?.id);
  const edited = Boolean(drafts);
  const names = Object.fromEntries(model.features.map((f) => [f.id, f.name || f.id]));
  const clean = (list: SheetSpec[]) => list.map((s) => ({ ...s, notes: s.notes.map((n) => n.trim()).filter(Boolean) }));
  const add = (target: string) => {
    const id = freshId('sheet', sheets.map((s) => s.id)), whole = target === '*';
    setChosen(id);
    onDraw(clean([...sheets, newSheet(id, whole ? null : target, whole ? state.project.name : (report!.bodies[target]?.name ?? target))]));
  };
  const picker = report?.ok && (
    <select className="sh-new" aria-label="New sheet" value="" disabled={busy} onChange={(e) => add(e.target.value)}>
      <option value="">New sheet…</option>
      {report.instances.length > 1 && <option value="*">Whole design</option>}
      {Object.entries(report.bodies).map(([id, b]) => <option key={id} value={id}>{b.name}</option>)}
    </select>
  );
  if (!sheet) return (
    <div className="st-start"><h2>Make a drawing</h2>
      <p>{report?.ok ? 'Choose a part or the whole design. The views and main dimensions are measured and drawn for you.' : 'Build a part first. Then you can make its drawing here.'}</p>{picker}</div>
  );
  return (
    <div className="sh-view">
      <div className="sh-bar">
        <div className="sh-tabs" role="tablist" aria-label="Sheets">{sheets.map((s) => <button key={s.id} role="tab" aria-selected={s.id === sheet.id} onClick={() => setChosen(s.id)}>{s.title || s.id}</button>)}</div>
        {picker}
        <span className="topbar-spacer" />
        {drawn && !edited && ['pdf', 'dxf', 'svg'].filter((e) => state.view[`drawing-${sheet.id}.${e}`]).map((e) => <a key={e} className="export-btn" href={state.view[`drawing-${sheet.id}.${e}`]}><ArrowDownToLine size={14} />{e.toUpperCase()}</a>)}
        <button className="subtle-btn" disabled={busy} onClick={() => { const rest = sheets.filter((s) => s.id !== sheet.id); if (rest.length) onDrafts(rest); else onRemoveLast(sheet.id); }}>Remove sheet</button>
        {edited && <button className="export-btn" disabled={busy} onClick={() => onDrafts(null)}>Discard changes</button>}
        <button className="primary-btn" disabled={busy || !report?.ok || (!edited && Boolean(current))} onClick={() => onDraw(clean(sheets))}>Update drawing</button>
      </div>
      <div className={`sh-body ${byHand ? '' : 'plain'}`}>
        <div className="sh-canvas">
          {(edited || !current) && <p className="sh-note" role="status">{problem || (edited ? 'You changed this sheet. Press Update drawing to redraw and save it.' : url ? 'Opening the drawing…' : 'The design changed after these sheets were drawn. Press Update drawing.')}</p>}
          {drawn?.issues.map((i) => <p key={i.id + i.message} className="st-alert">{i.id}: {i.message}</p>)}
          {drawn && drawn.issues.length > 0 && <p className="sh-note">PDF, DXF and SVG files are made when these points are fixed.</p>}
          {drawn && <Paper sheet={drawn} zoom={zoom} />}
        </div>
        {drawn && <div className="sh-zoom" role="group" aria-label="Zoom"><button aria-label="Smaller" onClick={() => setZoom(Math.max(0.5, zoom - 0.25))}><ZoomOut size={15} /></button><span>{Math.round(zoom * 100)}%</span><button aria-label="Larger" onClick={() => setZoom(Math.min(4, zoom + 0.25))}><ZoomIn size={15} /></button></div>}
        {byHand && <Inspector key={sheet.id} sheet={sheet} drawn={drawn} names={names} onChange={(change) => onDrafts(sheets.map((s) => (s.id === sheet.id ? { ...s, ...change } : s)))} />}
      </div>
    </div>
  );
}
