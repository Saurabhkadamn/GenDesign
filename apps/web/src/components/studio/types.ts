import type { SheetSpec } from './sheets';

export type Json = string | number | boolean | null | Json[] | { [key: string]: Json };
export type Ref = { [key: string]: Json };
export type Field = { type: string; label: string; required?: boolean; default?: Json; choices?: string[]; help?: string; target?: 'face' | 'edge'; of?: string[] };
export type Catalog = {
  features: Record<string, { label: string; group: string; help: string; fields: Record<string, Field> }>;
  profiles: Record<string, Record<string, Json>>;
  materials: Record<string, { name: string }>;
  materialNote: string;
  opens: string[];
  exports: string[];
};
export type Feature = { id: string; type: string; name?: string; suppressed?: boolean; inputs: Record<string, Json> };
export type Support = { type: string; name?: string; part?: string; faces?: Ref[]; [key: string]: Json | Ref[] | undefined };
export type Study = {
  id: string; name?: string; type: 'static' | 'modal' | 'buckling' | 'thermal'; quality?: string; fixtures?: Support[]; loads?: Support[];
  limits?: Record<string, Json>; modes?: number;
};
export type Calculation = { id: string; title?: string; note?: string; lines: { name: string; expression: string; unit?: string; note?: string }[] };
export type Model = {
  parameters: { name: string; value: Json; note?: string }[];
  features: Feature[];
  bodies: { id: string; name?: string; material?: string; color?: string; properties?: Record<string, Json>; partNumber?: string; revision?: string; description?: string }[];
  instances: { id: string; body: string; name?: string; position?: Json; rotation?: Json }[];
  checks: { id: string; name?: string; expression: string; source?: string }[];
  studies: Study[];
  drawings: SheetSpec[];
  calculations: Calculation[];
  allowedOverlaps: [string, string][];
};
export type Status = 'passed' | 'failed' | 'not_checked';
export type CheckResult = { id: string; name: string; expression: string; status: Status; actual?: number; limit?: number; message?: string; source?: string };
export type Clash = { a: string; b: string; names?: [string, string]; volumeMm3: number; allowed: boolean };
export type Report = {
  ok: boolean;
  parameters: Record<string, number>;
  features: { id: string; name: string; type: string; status: 'ok' | 'error' | 'suppressed'; message?: string; warnings?: string[] }[];
  bodies: Record<string, { name: string; volumeMm3: number; massKg: number | null; material: string | null; size: number[] }>;
  checks: CheckResult[];
  calculations?: { id: string; title: string; ok: boolean; lines: { name: string; value?: number; unit: string; message?: string }[] }[];
  interference: { status: Status; clashes: Clash[]; message?: string };
  instances: { id: string; body: string; name: string; color: string }[];
  bom: { body: string; name: string; quantity: number; material: string | null; massEachKg: number | null }[];
  flats: Record<string, unknown>;
  totalMassKg: number | null;
};
export type Changes = {
  parameters: { name: string; before: number | null; after: number | null }[];
  features: { id: string; before: string | null; after: string | null; message?: string }[];
  bodies: { id: string; volumeMm3Before: number | null; volumeMm3After: number | null; massKgBefore: number | null; massKgAfter: number | null; sizeBefore: number[] | null; sizeAfter: number[] | null }[];
  checks: { id: string; name: string; before: string | null; after: string | null; actualBefore?: number; actualAfter?: number; limit?: number }[];
  calculations?: { id: string; title: string; name: string; unit: string; before: number | null; after: number | null }[];
  newClashes: Clash[];
  newProblems: { id: string; name: string }[];
};
export type StudyResult = {
  id: string; name: string; type: Study['type']; status: Status; results: Record<string, Json>; limits: { name: string; status: Status; actual?: number; limit?: number; unit?: string; rule?: string; message?: string }[];
  warnings: string[]; assumptions: string[]; reliable: Record<string, boolean>; refinementChange: Record<string, Json>; balance?: Record<string, Json>;
  solver: { cells: number; unknowns: number; cellMm: number };
};
export type Job = {
  id: string; kind: string; status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'; progress?: string | null; base_number: number; created_at: string;
  request: { study?: string };
  result: { message?: string; changes?: Changes; report?: Report; study?: StudyResult; exports?: { name: string | null; format: string; ok: boolean; note?: string }[]; usage?: { model: string; input: number; cached: number; output: number; cost?: number }; summary?: Record<string, Json> } | null;
  links?: Record<string, string>;
};
export type UploadFile = { id: string; name: string; stored_name: string; bytes: number; summary: Record<string, Json> | null };
/** What the engine found, not what the assistant says. Versions from before this existed have none. */
export type Verdict = { open: string[]; notes: string[]; opened: boolean; why: string[] };
export type StudioState = {
  project: { id: string; name: string };
  number: number; model: Model; report: Report | null; changes: Changes | null; view: Record<string, string>;
  history: { number: number; parent_number: number; author: 'user' | 'assistant'; message: string; changes: Changes | null; verdict: Verdict | null; created_at: string }[];
  messages: { id: number; role: 'user' | 'assistant'; content: string }[];
  files: UploadFile[]; aiReady: boolean; active: Job | null; studies: Job[];
};
export type Face = { start: number; count: number; feature: string; kind: string; center: number[]; area: number; hole?: boolean; radius?: number; ref: Ref };
export type Edge = { points: number[][]; features: string[]; kind: string; length: number; radius?: number; ref: Ref };
export type Topology = { bodies: Record<string, { faces: Face[]; edges: Edge[] }>; instances: Record<string, { body: string; matrix: number[] }> };
export type Pick = { instance: string; body: string; target: 'face' | 'edge'; index: number; feature: string; ref: Ref; label: string };
export type Operation = { op: string; [key: string]: unknown };

export const round = (value: number | null | undefined, digits = 4) =>
  value === null || value === undefined ? '–' : Number((Math.abs(value) < 1e-12 ? 0 : value).toPrecision(digits)).toLocaleString('en', { maximumFractionDigits: 6 });
export const words = (ref: Ref) => {
  if (ref.id) return `Face of ${ref.feature ?? String(ref.id).split('/')[0]}`;
  if (ref.meets) return `Edge between ${(ref.between as string[] | undefined ?? (ref.meets as string[]).map((n) => n.split('/')[0])).join(' and ')}`;
  return Object.entries(ref).filter(([k]) => k !== 'expect').map(([k, v]) => (v === true ? k : `${k} ${Array.isArray(v) ? v.map((x) => (typeof x === 'number' ? round(x) : x)).join(', ') : v}`)).join(' · ');
};
