// Try the connected AI model on real design requests and show the result, time and cost of each.
//   node scripts/local/try-model.mjs                 (all requests below)
//   node scripts/local/try-model.mjs --only=pump     (one of them)
//   node scripts/local/try-model.mjs --brief="..."   (your own request)
//   node scripts/local/try-model.mjs --set=hard      (five hard published problems; add --only=cycloid for one)
// The hard set comes from fixtures/hard-tests.json. It also saves a STEP file of every version, for the
// independent check: scripts/evaluation/hard_checks.py.
// Connect the model first in the local app: Settings, Models. This script never reads or changes the key.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const API = process.env.FORMA_API_ORIGIN ?? 'http://127.0.0.1:8000';
const ORIGIN = process.env.FORMA_ORIGIN ?? 'http://127.0.0.1:3000';
const folder = path.resolve(import.meta.dirname, '../../.forma-local');

// From different fields on purpose. The second message of each is a change to the finished design.
const REQUESTS = {
  bearing: [
    'Design a pillow block for a 25 mm shaft: a base with two mounting slots, a housing, a deep groove ball bearing, a cap and four screws. Check that nothing clashes.',
    'Change the shaft to 30 mm and adjust everything that depends on it.',
  ],
  pump: [
    'Design an external gear pump for about 10 litres per minute at 1500 rpm and 100 bar: housing, two gears with shafts, cover, inlet and outlet ports and screws. Show the calculation of the displacement.',
    'Make the cover 4 mm thicker and keep the screws correct.',
  ],
  gripper: [
    'Design a parallel gripper for a robot that holds boxes from 40 to 90 mm wide and up to 2 kg, with two jaws on linear guides and a pneumatic cylinder. Include the parts list.',
    'The boxes can now be up to 120 mm wide.',
  ],
  enclosure: [
    'Design a sheet metal enclosure for a 160 x 100 mm circuit board with four standoffs, ventilation slots, a removable lid and two cable glands.',
    'Move both cable glands to the short side.',
  ],
};

const jar = new Map();
async function call(route, body) {
  const response = await fetch(`${API}/api/${route}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: {
      Origin: ORIGIN,
      'Content-Type': 'application/json',
      Cookie: [...jar].map(([k, v]) => `${k}=${v}`).join('; '),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  for (const cookie of response.headers.getSetCookie())
    jar.set(...cookie.split(';')[0].split(/=(.*)/s));
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`${route}: ${response.status} ${value.error ?? ''}`);
  return value;
}

const option = (name) =>
  process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3);
const hard = option('set') === 'hard';
const LIMIT_MS = (hard ? 60 : 20) * 60 * 1000;
if (hard) {
  const { tests } = JSON.parse(
    readFileSync(path.resolve(import.meta.dirname, '../../fixtures/hard-tests.json')),
  );
  for (const name of Object.keys(REQUESTS)) delete REQUESTS[name];
  for (const [name, test] of Object.entries(tests)) REQUESTS[name] = test.messages;
}
const chosen = option('brief')
  ? { own: [option('brief')] }
  : option('only')
    ? { [option('only')]: REQUESTS[option('only')] }
    : REQUESTS;
if (Object.values(chosen).some((messages) => !messages)) {
  console.error(`Unknown request. Choose one of: ${Object.keys(REQUESTS).join(', ')}`);
  process.exit(1);
}

await call('auth/login', JSON.parse(readFileSync(path.join(folder, 'account.json'))));
const rows = await call('admin/models');
const own = rows.find((m) => m.role === 'cad'),
  standard = rows.find((m) => m.role === 'coordinator');
const working = [own, standard]
  .map((m) => (m?.pending ? m.activeConfig : m))
  .find((m) => m?.active && m?.tested_at);
if (!working) {
  console.error('No AI model is active. Open Settings, Models: Save, Test, then Activate.');
  process.exit(1);
}
console.log(`Model: ${working.model_id}\n`);

/** Save a STEP file of the open version next to the results. */
async function saveStep(base, number, name) {
  try {
    const { job } = await call(`${base}/exports`, { base: number, formats: ['step'] });
    let now;
    do {
      await new Promise((r) => setTimeout(r, 1000));
      now = await call(`${base}/jobs/${job}`);
    } while (['queued', 'running'].includes(now.status));
    const link = Object.values(now.links ?? {})[0];
    if (!link) return `not exported: ${now.result?.message ?? now.status}`;
    const file = path.join(folder, `${name}.step`);
    writeFileSync(file, Buffer.from(await (await fetch(link)).arrayBuffer()));
    return file;
  } catch (error) {
    return `not exported: ${error.message}`;
  }
}

const results = [];
for (const [name, messages] of Object.entries(chosen)) {
  const project = await call('projects', { name: `Model test: ${name}` });
  const base = `studio/${project.id ?? project.project.id}`;
  for (const [step, message] of messages.entries()) {
    const before = await call(base),
      started = Date.now();
    const { job } = await call(`${base}/chat`, { base: before.number ?? 0, message });
    let now;
    do {
      await new Promise((r) => setTimeout(r, 1000));
      now = await call(`${base}/jobs/${job}`);
    } while (['queued', 'running'].includes(now.status) && Date.now() - started < LIMIT_MS);
    if (['queued', 'running'].includes(now.status)) await call(`${base}/jobs/${job}/cancel`, {});
    const after = await call(base),
      report = after.report,
      usage = now.result?.usage ?? {};
    const row = {
      request: name,
      step: step ? 'change' : 'new',
      status: now.status,
      savedVersion: after.number !== before.number,
      seconds: Math.round((Date.now() - started) / 1000),
      parts: report?.bom?.reduce((sum, b) => sum + b.quantity, 0) ?? 0,
      failedRules: report?.checks?.filter((c) => c.status !== 'passed').map((c) => c.id) ?? [],
      // "No clashes" counts only when every pair was really tested.
      clashes:
        report?.interference?.status === 'not_checked'
          ? null
          : (report?.interference?.clashes?.filter((c) => !c.allowed).length ?? null),
      usage,
      answer:
        after.messages?.findLast((m) => m.role === 'assistant')?.content ??
        now.result?.message ??
        '',
      page: `${ORIGIN}/${base}`,
    };
    if (hard && row.savedVersion)
      row.step3d = await saveStep(base, after.number, `hard-${name}-${row.step}`);
    results.push(row);
    console.log(
      `${row.request} (${row.step}): ${row.status}, ${row.savedVersion ? 'saved' : 'NOTHING SAVED'}, ${row.seconds} s, ` +
        `${row.parts} parts, ${row.failedRules.length} failed rules, ${row.clashes ?? '?'} clashes, ` +
        `${usage.cost == null ? 'cost not reported' : `$${Number(usage.cost).toFixed(4)}`}\n  ${row.page}\n  ${String(row.answer).replace(/\s+/g, ' ').slice(0, 300)}`,
    );
    if (!row.savedVersion) break; // there is no design to change
  }
}
const cost = results.reduce((sum, r) => sum + Number(r.usage.cost ?? 0), 0);
console.log(
  `\n${results.filter((r) => r.savedVersion).length} of ${results.length} requests saved a design. Reported cost: $${cost.toFixed(4)}`,
);
mkdirSync(folder, { recursive: true });
const file = path.join(folder, `model-test-${Date.now()}.json`);
writeFileSync(file, JSON.stringify({ model: working.model_id, results }, null, 2));
console.log(`Details: ${file}`);
