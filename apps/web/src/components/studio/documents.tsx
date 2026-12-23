'use client';
import { useState } from 'react';
import { ArrowDownToLine } from 'lucide-react';
import { freshId } from './feature-form';
import { round, type Calculation, type Operation, type StudioState } from './types';

type Send = (operations: Operation[], message: string) => void;
const OWN = [['partNumber', 'Part number', 64], ['revision', 'Rev.', 16], ['description', 'Description', 200]] as const;

/** Text for a spreadsheet. A leading sign would make it a formula there, so it is made plain text. */
const cell = (value: unknown) => {
  const text = String(value ?? ''), safe = typeof value === 'string' && /^\s*[=+\-@]/.test(text) ? `'${text}` : text;
  return /[",\r\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
};

export function PartsListView({ state, busy, onSend }: { state: StudioState; busy: boolean; onSend: Send }) {
  const { model, report } = state;
  const [edits, setEdits] = useState<Record<string, Record<string, string>>>({});
  if (!report?.bom.length) return <div className="st-start"><h2>Parts list</h2><p>Every part of your design is counted here, with its material and weight. Add a part first.</p></div>;
  const rows = report.bom.map((row, i) => {
    const own = model.bodies.find((b) => b.id === row.body);
    const text = Object.fromEntries(OWN.map(([key]) => [key, edits[row.body]?.[key] ?? own?.[key] ?? '']));
    return { ...row, item: i + 1, text, total: row.massEachKg === null ? null : row.massEachKg * row.quantity };
  });
  const save = () => {
    onSend(Object.entries(edits).map(([id, change]) => ({ op: 'set_body', body: { id, ...Object.fromEntries(Object.entries(change).map(([k, v]) => [k, v.trim() || null])) } })), 'Edited the parts list');
    setEdits({});
  };
  const download = () => {
    const lines = [['Item', 'Part number', 'Revision', 'Name', 'Description', 'Material', 'Quantity', 'Weight each (kg)', 'Weight total (kg)'],
      ...rows.map((r) => [r.item, r.text.partNumber, r.text.revision, r.name, r.text.description, r.material, r.quantity, r.massEachKg, r.total])];
    const link = document.createElement('a'), href = URL.createObjectURL(new Blob(['\ufeff' + lines.map((l) => l.map(cell).join(',')).join('\r\n')], { type: 'text/csv' }));
    link.href = href;
    link.download = `${state.project.name.replace(/[^\w-]+/g, '-') || 'design'}-parts.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  const changed = Object.keys(edits).length > 0, missing = rows.filter((r) => !r.text.partNumber).length;
  return (
    <div className="dc-view">
      <div className="st-row"><h2>Parts list</h2><span className="st-actions">
        {changed && <button className="export-btn" onClick={() => setEdits({})}>Discard changes</button>}
        {changed ? <button className="primary-btn" disabled={busy} onClick={save}>Save changes</button> : <button className="export-btn" onClick={download}><ArrowDownToLine size={14} />Download for Excel (CSV)</button>}</span></div>
      <div className="dc-scroll"><table className="dc-table">
        <thead><tr><th>Item</th>{OWN.slice(0, 2).map(([, name]) => <th key={name}>{name}</th>)}<th>Name</th><th>Description</th><th>Material</th><th>Qty</th><th>Each</th><th>Total</th></tr></thead>
        <tbody>{rows.map((r) => {
          const input = ([key, name, max]: (typeof OWN)[number]) => <td key={key} className={`dc-${key}`}><input aria-label={`${name} of ${r.name}`} value={r.text[key]} maxLength={max} disabled={busy} onChange={(e) => setEdits({ ...edits, [r.body]: { ...edits[r.body], [key]: e.target.value } })} /></td>;
          return <tr key={r.body}><td>{r.item}</td>{input(OWN[0])}{input(OWN[1])}<td>{r.name}</td>{input(OWN[2])}<td>{r.material ?? '–'}</td><td>{r.quantity}</td><td className="dc-number">{round(r.massEachKg)} kg</td><td className="dc-number">{round(r.total)} kg</td></tr>;
        })}</tbody>
        <tfoot><tr><td colSpan={6}>Total</td><td>{rows.reduce((n, r) => n + r.quantity, 0)}</td><td /><td className="dc-number">{round(report.totalMassKg)} kg</td></tr></tfoot>
      </table></div>
      {missing > 0 && <p className="st-muted">{missing} {missing === 1 ? 'part has' : 'parts have'} no part number yet. Weights need a material, which you choose in the 3D model view.</p>}
    </div>
  );
}

const LINE = { name: '', expression: '', unit: '', note: '' };

function CalculationForm({ initial, busy, onSave, onClose }: { initial: Calculation; busy: boolean; onSave: (c: Calculation) => void; onClose: () => void }) {
  const [item, setItem] = useState(initial);
  const line = (index: number, change: Partial<typeof LINE>) => setItem({ ...item, lines: item.lines.map((l, i) => (i === index ? { ...l, ...change } : l)) });
  return (
    <form className="st-box dc-form" onSubmit={(e) => { e.preventDefault(); onSave({ ...item, lines: item.lines.filter((l) => l.name.trim() || l.expression.trim()).map((l) => ({ ...l, name: l.name.trim() })) }); }}>
      <div className="sh-pair"><label>Title<input required value={item.title ?? ''} onChange={(e) => setItem({ ...item, title: e.target.value })} /></label>
        <label>What you assume<input value={item.note ?? ''} placeholder="Load shared equally by 4 bolts" onChange={(e) => setItem({ ...item, note: e.target.value })} /></label></div>
      <div className="dc-lines"><span>Name</span><span>Formula</span><span>Unit</span><span>Source or note</span><span />
        {item.lines.map((l, i) => [
          <input key={`n${i}`} aria-label="Name" required={i === 0} pattern="[A-Za-z][A-Za-z0-9_]*" title="Letters, digits and _, starting with a letter" value={l.name} placeholder="stress" onChange={(e) => line(i, { name: e.target.value })} />,
          <input key={`f${i}`} aria-label="Formula" required={i === 0} value={l.expression} placeholder="force / area" onChange={(e) => line(i, { expression: e.target.value })} />,
          <input key={`u${i}`} aria-label="Unit" value={l.unit} placeholder="MPa" onChange={(e) => line(i, { unit: e.target.value })} />,
          <input key={`s${i}`} aria-label="Source or note" value={l.note} onChange={(e) => line(i, { note: e.target.value })} />,
          <button key={`r${i}`} type="button" className="subtle-btn" disabled={item.lines.length === 1} onClick={() => setItem({ ...item, lines: item.lines.filter((_, n) => n !== i) })}>Remove</button>,
        ])}</div>
      <p className="st-muted">A line can use your parameters, the lines above it, and mass(), volume(part), size_x(part), gap(a, b). Work in mm, N, MPa and kg; angles are in degrees.</p>
      <div className="st-actions"><button type="button" className="subtle-btn" onClick={() => setItem({ ...item, lines: [...item.lines, LINE] })}>Add a line</button><span className="topbar-spacer" />
        <button type="button" className="export-btn" onClick={onClose}>Cancel</button><button className="primary-btn" disabled={busy}>Save</button></div>
    </form>
  );
}

export function CalculationsView({ state, busy, onSend, onAsk }: { state: StudioState; busy: boolean; onSend: Send; onAsk: () => void }) {
  const [editing, setEditing] = useState<Calculation | null>(null);
  const { calculations } = state.model;
  const form = editing && <CalculationForm key={editing.id} initial={editing} busy={busy} onClose={() => setEditing(null)} onSave={(c) => {
    // A new one is named after its title, so a check can say calc(plate_bending, stress).
    const word = c.title?.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+|_+$/g, '').slice(0, 40), ids = calculations.map((x) => x.id);
    if (word && !ids.includes(c.id)) c = { ...c, id: ids.includes(word) ? freshId(word, ids) : word };
    onSend([{ op: 'set_calculation', calculation: c }], `Saved calculation ${c.title}`); setEditing(null); }} />;
  const start = () => setEditing({ id: freshId('calculation', calculations.map((c) => c.id)), title: '', note: '', lines: [LINE] });
  if (!calculations.length && !form) return (
    <div className="st-start"><h2>Calculations</h2><p>Bolt stress, beam bending, gear ratios. The numbers use your design and are worked out again after every change.</p>
      <div className="st-actions"><button className="primary-btn" disabled={busy} onClick={start}>Write a calculation</button><button className="export-btn" onClick={onAsk}>Ask the AI</button></div></div>
  );
  return (
    <div className="dc-view">
      <div className="st-row"><h2>Calculations</h2>{!editing && <button className="primary-btn" disabled={busy} onClick={start}>New calculation</button>}</div>
      {calculations.map((c) => {
        const result = state.report?.calculations?.find((r) => r.id === c.id);
        return editing?.id === c.id ? form : (
          <section key={c.id} className="st-box">
            <div className="st-row"><h3>{c.title || c.id}</h3><span className="st-actions"><button className="subtle-btn" disabled={busy} onClick={() => onSend([{ op: 'remove_calculation', id: c.id }], `Removed calculation ${c.title || c.id}`)}>Remove</button>
              <button className="export-btn" onClick={() => setEditing({ ...c, lines: c.lines.map((l) => ({ ...LINE, ...l })) })}>Edit</button></span></div>
            {c.note && <p className="st-muted">{c.note}</p>}
            <div className="dc-scroll"><table className="dc-table"><tbody>{c.lines.map((l) => {
              const row = result?.lines.find((r) => r.name === l.name);
              return <tr key={l.name}><th scope="row">{l.name}</th><td><code>{l.expression}</code></td><td className="dc-value">{row?.message ? <span className="st-alert">{row.message}</span> : <>{round(row?.value, 6)} {l.unit}</>}</td><td className="st-muted">{l.note}</td></tr>;
            })}</tbody></table></div>
          </section>
        );
      })}
      {editing && !calculations.some((c) => c.id === editing.id) && form}
      <p className="st-muted">To make a result a rule, open Checks and write for example calc({calculations[0]?.id ?? 'bolt'}, {calculations[0]?.lines[0]?.name ?? 'stress'}) &lt; 80.</p>
    </div>
  );
}
