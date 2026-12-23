'use client';
import {
  ArrowUpFromLine, Blend, Box, Circle, CircleDot, Code, Cog, Copy, Cylinder, Expand, FlipHorizontal2, FoldVertical, Import, Layers, Move3d, PenLine,
  RefreshCcwDot, RotateCw, Scan, Scissors, Slice, Spline, SquaresUnite, Torus, Triangle, type LucideIcon,
} from 'lucide-react';
import type { Catalog } from './types';

const ICONS: Record<string, LucideIcon> = {
  sketch: PenLine, extrude: ArrowUpFromLine, revolve: RotateCw, sweep: Spline, loft: Layers, box: Box, cylinder: Cylinder, sphere: Circle, torus: Torus, gear: Cog,
  bent_sheet: FoldVertical, hole: CircleDot, fillet: Blend, chamfer: Slice, shell: Scan, draft: Triangle, push_pull: Expand, remove_faces: Scissors, resize_hole: CircleDot,
  linear_pattern: Copy, circular_pattern: RefreshCcwDot, mirror: FlipHorizontal2, combine: SquaresUnite, move_body: Move3d, import: Import, code: Code,
};
export function FeatureIcon({ type }: { type: string }) {
  const Icon = ICONS[type] ?? Box;
  return <Icon size={15} strokeWidth={1.7} aria-hidden />;
}

/** The commands people use most are one click away. The rest are one list away. */
const DIRECT = ['sketch', 'extrude', 'revolve', 'box', 'cylinder', 'hole', 'fillet', 'chamfer', 'shell', 'push_pull', 'linear_pattern', 'circular_pattern', 'mirror', 'combine'];
const BREAK = ['box', 'hole', 'push_pull', 'linear_pattern', 'combine'];
const SHORT: Record<string, string> = { push_pull: 'Push/pull', linear_pattern: 'Pattern', circular_pattern: 'Circular', combine: 'Combine' };

export function CommandBar({ catalog, busy, onAdd }: { catalog: Catalog; busy: boolean; onAdd: (type: string) => void }) {
  const rest = Object.entries(catalog.features).filter(([key]) => !DIRECT.includes(key));
  const groups = [...new Set(rest.map(([, f]) => f.group))];
  return (
    <div className="st-commands" role="toolbar" aria-label="Add a feature">
      {DIRECT.filter((key) => catalog.features[key]).map((key) => (
        <button key={key} className={BREAK.includes(key) ? 'st-break' : ''} disabled={busy} title={catalog.features[key].label} onClick={() => onAdd(key)}>
          <FeatureIcon type={key} />{SHORT[key] ?? catalog.features[key].label}
        </button>
      ))}
      <select className="st-more" aria-label="More features" value="" disabled={busy} onChange={(e) => onAdd(e.target.value)}>
        <option value="">More…</option>
        {groups.map((group) => <optgroup key={group} label={group}>{rest.filter(([, f]) => f.group === group).map(([key, f]) => <option key={key} value={key}>{f.label}</option>)}</optgroup>)}
      </select>
    </div>
  );
}
