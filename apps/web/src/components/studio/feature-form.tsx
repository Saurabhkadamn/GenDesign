'use client';
import { useState } from 'react';
import { words, type Catalog, type Feature, type Field, type Json, type Model, type Operation, type Pick, type Ref, type UploadFile } from './types';

/** Numbers stay numbers; anything else is a formula. */
export const read = (text: string): Json => (text.trim() === '' ? null : Number.isFinite(Number(text)) ? Number(text) : text.trim());
export const show = (value: Json | undefined): string => (value === null || value === undefined ? '' : String(value));
const rows = (text: string) => text.split('\n').filter((l) => l.trim()).map((l) => l.split(/[,;\t]/).map((v) => read(v) ?? 0));
export const freshId = (base: string, taken: string[]) => {
  let n = 1;
  while (taken.includes(`${base}_${n}`)) n += 1;
  return `${base}_${n}`;
};

export function RefPicker({ value, many, target, picks, onChange }: { value: Ref[]; many: boolean; target: 'face' | 'edge'; picks: Pick[]; onChange: (refs: Ref[]) => void }) {
  const usable = picks.filter((p) => p.target === target);
  return (
    <div className="st-refs">
      {value.map((ref, i) => (
        <div key={i} className="st-chip"><span>{words(ref)}</span><button type="button" aria-label="Remove" onClick={() => onChange(value.filter((_, n) => n !== i))}>×</button></div>
      ))}
      <button type="button" className="subtle-btn" disabled={!usable.length} onClick={() => onChange(many ? [...value, ...usable.map((p) => p.ref)] : [usable[usable.length - 1].ref])}>
        {usable.length ? `Use the selected ${target}${usable.length > 1 && many ? `s (${usable.length})` : ''}` : `Click ${target === 'edge' ? 'an edge' : 'a face'} in the 3D view`}
      </button>
    </div>
  );
}

function Profiles({ value, catalog, files, onChange }: { value: Ref[]; catalog: Catalog; files: UploadFile[]; onChange: (v: Ref[]) => void }) {
  const set = (i: number, item: Ref) => onChange(value.map((v, n) => (n === i ? item : v)));
  return (
    <div className="st-stack">
      {value.map((item, i) => {
        const kind = String(item.kind), simple = !['polyline', 'path', 'constrained'].includes(kind);
        return (
          <fieldset key={i} className="st-box">
            <div className="st-row">
              <select aria-label="Shape" value={kind} onChange={(e) => set(i, { kind: e.target.value })}>{Object.keys(catalog.profiles).map((k) => <option key={k}>{k}</option>)}</select>
              <button type="button" className="subtle-btn" onClick={() => onChange(value.filter((_, n) => n !== i))}>Remove</button>
            </div>
            {simple ? (
              <div className="st-grid">
                {Object.entries(catalog.profiles[kind]).map(([key, standard]) => (
                  <label key={key}>{key}
                    {key === 'file'
                      ? <FileSelect value={show(item[key])} files={files} drawing onChange={(v) => set(i, { ...item, [key]: v })} />
                      : <input value={show(item[key])} placeholder={show(standard)} onChange={(e) => set(i, { ...item, [key]: ['code', 'layer'].includes(key) ? e.target.value : e.target.value })} />}
                  </label>
                ))}
              </div>
            ) : <JsonBox value={item} onChange={(v) => set(i, v as Ref)} />}
          </fieldset>
        );
      })}
      <button type="button" className="subtle-btn" onClick={() => onChange([...value, { kind: 'rectangle' }])}>Add a shape</button>
    </div>
  );
}

function JsonBox({ value, onChange }: { value: Json; onChange: (v: Json) => void }) {
  const [text, setText] = useState(() => JSON.stringify(value, null, 1));
  const [wrong, setWrong] = useState(false);
  return (
    <textarea rows={8} spellCheck={false} aria-invalid={wrong} className="st-code" value={text} onChange={(e) => {
      setText(e.target.value);
      try {
        onChange(JSON.parse(e.target.value));
        setWrong(false);
      } catch {
        setWrong(true);
      }
    }} />
  );
}

function FileSelect({ value, files, drawing, onChange }: { value: string; files: UploadFile[]; drawing?: boolean; onChange: (v: string) => void }) {
  const usable = files.filter((f) => f.summary?.usable && (drawing ? Number(f.summary.outlines) > 0 : ['solid', 'mesh'].includes(String(f.summary.kind))));
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">Choose a file</option>
      {usable.map((f) => <option key={f.id} value={f.stored_name}>{f.name}</option>)}
    </select>
  );
}

function Input({ name, field, value, model, feature, catalog, picks, files, onChange }: {
  name: string; field: Field; value: Json | undefined; model: Model; feature: Feature; catalog: Catalog; picks: Pick[]; files: UploadFile[]; onChange: (v: Json) => void;
}) {
  const at = model.features.findIndex((f) => f.id === feature.id);
  const earlier = (at < 0 ? model.features : model.features.slice(0, at)).filter((f) => !field.of || field.of.includes(f.type));
  const bodies = model.features.filter((f) => f.inputs.operation === 'new' || f.id === model.features.find((x) => 'operation' in catalog.features[x.type].fields)?.id).map((f) => f.id);
  switch (field.type) {
    case 'choice':
      return <select value={show(value ?? field.default)} onChange={(e) => onChange(e.target.value)}>{field.choices!.map((c) => <option key={c}>{c}</option>)}</select>;
    case 'bool':
      return <input type="checkbox" checked={Boolean(value ?? field.default)} onChange={(e) => onChange(e.target.checked)} />;
    case 'feature':
      return <select value={show(value)} onChange={(e) => onChange(e.target.value)}><option value="">Choose</option>{earlier.map((f) => <option key={f.id} value={f.id}>{f.name || f.id}</option>)}</select>;
    case 'body':
      return <select value={show(value)} onChange={(e) => onChange(e.target.value || null)}><option value="">Automatic</option>{bodies.map((b) => <option key={b}>{b}</option>)}</select>;
    case 'features':
    case 'bodies':
      return (
        <select multiple size={4} value={(value as string[]) ?? []} onChange={(e) => onChange([...e.target.selectedOptions].map((o) => o.value))}>
          {(field.type === 'bodies' ? bodies : earlier.map((f) => f.id)).map((id) => <option key={id}>{id}</option>)}
        </select>
      );
    case 'ref':
      return <RefPicker value={value ? [value as Ref] : []} many={false} target={field.target!} picks={picks} onChange={(v) => onChange(v[0] ?? null)} />;
    case 'refs':
      return <RefPicker value={(value as Ref[]) ?? []} many target={field.target!} picks={picks} onChange={onChange} />;
    case 'profiles':
      return <Profiles value={(value as Ref[]) ?? []} catalog={catalog} files={files} onChange={onChange} />;
    case 'file':
      return <FileSelect value={show(value)} files={files} onChange={onChange} />;
    case 'code':
      return <textarea className="st-code" rows={12} spellCheck={false} defaultValue={show(value) || 'def build(p, body):\n    return cq.Workplane().box(10, 10, 10)\n'} onChange={(e) => onChange(e.target.value)} />;
    case 'points2':
    case 'points3':
      return <textarea rows={3} placeholder={field.type === 'points2' ? 'x, y  (one per line)' : 'x, y, z  (one per line)'} defaultValue={((value as Json[][]) ?? []).map((r) => r.join(', ')).join('\n')} onChange={(e) => onChange(rows(e.target.value))} />;
    case 'segments':
      return <textarea rows={4} placeholder="length, bend angle  (one per line)" defaultValue={((value as Ref[]) ?? []).map((s) => `${s.length}, ${s.bend ?? 0}`).join('\n')}
        onChange={(e) => onChange(rows(e.target.value).map(([length, bend]) => ({ length, bend: bend ?? 0 })))} />;
    case 'point2':
    case 'point3':
    case 'vector': {
      const size = field.type === 'point2' ? 2 : 3;
      const current = (Array.isArray(value) ? value : (field.default as Json[])) ?? Array(size).fill(0);
      return <span className="st-triple">{Array.from({ length: size }, (_, i) => (
        <input key={i} aria-label={`${field.label} ${'XYZ'[i]}`} value={show(current[i])} onChange={(e) => onChange(current.map((v, n) => (n === i ? e.target.value : v)))} />
      ))}</span>;
    }
    default:
      return <input name={name} value={show(value)} placeholder={show(field.default)} onChange={(e) => onChange(e.target.value === '' ? null : e.target.value)} />;
  }
}

/** Text typed in number boxes becomes a number where it is one. */
function tidy(value: Json, type: string): Json {
  if (['code', 'choice', 'feature', 'features', 'body', 'bodies', 'file', 'bool'].includes(type)) return value;
  if (typeof value === 'string') return read(value);
  if (Array.isArray(value)) return value.map((v) => tidy(v, type));
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.entries(value).filter(([, v]) => v !== '').map(([k, v]) => [k, ['kind', 'file', 'layer', 'code', 'feature', 'between', 'normal', 'parallel', 'extreme', 'id', 'meets', 'beside', 'ends'].includes(k) ? v : tidy(v, type)]));
  return value;
}

export function FeatureForm({ initial, isNew, after, model, catalog, picks, files, busy, onSend, onClose }: {
  initial: Feature; isNew: boolean; after?: string; model: Model; catalog: Catalog; picks: Pick[]; files: UploadFile[]; busy: boolean;
  onSend: (operations: Operation[], message: string, preview: boolean) => void; onClose: () => void;
}) {
  const [feature, setFeature] = useState(initial);
  const spec = catalog.features[feature.type];
  function send(preview: boolean) {
    const inputs = Object.fromEntries(Object.entries(feature.inputs).map(([k, v]) => [k, tidy(v, spec.fields[k].type)]));
    const clean = isNew ? Object.fromEntries(Object.entries(inputs).filter(([, v]) => v !== null)) : inputs;
    onSend([isNew ? { op: 'add_feature', feature: { ...feature, inputs: clean }, ...(after ? { after } : {}) } : { op: 'update_feature', id: feature.id, name: feature.name || feature.id, inputs }],
      `${isNew ? 'Added' : 'Changed'} ${feature.name || spec.label}`, preview);
  }
  return (
    <form className="st-form" onSubmit={(e) => { e.preventDefault(); send(false); }}>
      <div className="st-row"><h3>{isNew ? `New ${spec.label.toLowerCase()}` : spec.label}</h3><button type="button" className="subtle-btn" onClick={onClose}>Close</button></div>
      <p className="st-muted">{spec.help}</p>
      <label>Name<input value={feature.name ?? ''} placeholder={feature.id} onChange={(e) => setFeature({ ...feature, name: e.target.value })} /></label>
      {Object.entries(spec.fields).map(([key, field]) => (
        <label key={key} className={field.type === 'bool' ? 'st-check' : undefined}>
          <span>{field.label}{field.required && ' *'}</span>
          <Input name={key} field={field} value={feature.inputs[key]} model={model} feature={feature} catalog={catalog} picks={picks} files={files}
            onChange={(value) => setFeature((f) => ({ ...f, inputs: { ...f.inputs, [key]: value } }))} />
          {field.help && <small>{field.help}</small>}
        </label>
      ))}
      <div className="st-actions">
        <button type="button" className="export-btn" disabled={busy} onClick={() => send(true)}>Preview</button>
        <button className="primary-btn" disabled={busy}>Apply</button>
      </div>
    </form>
  );
}
