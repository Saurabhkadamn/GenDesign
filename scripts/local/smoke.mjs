// End-to-end check of the Design Studio against a running local stack (npm run local).
//   node scripts/local/smoke.mjs
// It signs in with the local account, connects a scripted stand-in for the AI model,
// and drives every studio route: chat, preview, edit, undo, simulate, export, upload and import.
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { crc32, deflateSync } from 'node:zlib';
import { accounts } from './smoke-accounts.mjs';
import { customers } from './smoke-customers.mjs';
import { VERSION_SCRIPTS, versions } from './smoke-versions.mjs';

const API = process.env.FORMA_API_ORIGIN ?? 'http://127.0.0.1:8000';
const ORIGIN = process.env.FORMA_ORIGIN ?? 'http://127.0.0.1:3000';
const account = JSON.parse(
  readFileSync(
    process.env.FORMA_ACCOUNT ??
      path.resolve(import.meta.dirname, '../../.forma-local/account.json'),
  ),
);
// Shapevio in containers reaches the stand-in model by another name than this computer does.
const MODEL_HOST = process.env.FORMA_MODEL_HOST ?? '127.0.0.1';

const at = (x, y, z) => [x, y, z];
const corners = [
  ['a', 1, 1],
  ['b', -1, 1],
  ['c', -1, -1],
  ['d', 1, -1],
];
const feature = (id, type, name, inputs) => ({
  op: 'add_feature',
  feature: { id, type, name, inputs },
});
const screwAt = (sx, sy) => [`${sx}*(length/2 - 7)`, `${sy}*(width/2 - 7)`];
const PUMP = [
  ...Object.entries({
    gear_module: 3,
    teeth: 14,
    gear_width: 20,
    clearance: 0.1,
    wall: 14,
    back: 12,
    cover_thickness: 10,
    shaft: 14,
    port: 12,
    screw_diameter: 6,
    screw_length: 25,
    centre_distance: 'gear_module*teeth',
    tip: 'gear_module*(teeth+2)',
    length: 'centre_distance+tip+2*wall',
    width: 'tip+2*wall',
    top: 'back+gear_width',
  }).map(([name, value]) => ({ op: 'set_parameter', parameter: { name, value } })),
  feature('housing', 'box', 'Housing', {
    length: 'length',
    width: 'width',
    height: 'top',
    operation: 'new',
  }),
  feature('cavity_a', 'cylinder', 'Drive gear cavity', {
    diameter: 'tip+2*clearance',
    height: 'gear_width+1',
    position: at('-centre_distance/2', 0, 'back'),
    operation: 'cut',
    body: 'housing',
  }),
  feature('cavity_b', 'cylinder', 'Driven gear cavity', {
    diameter: 'tip+2*clearance',
    height: 'gear_width+1',
    position: at('centre_distance/2', 0, 'back'),
    operation: 'cut',
    body: 'housing',
  }),
  feature('bores', 'cylinder', 'Drive shaft bore', {
    diameter: 'shaft+0.1',
    height: 'back+2',
    position: at('-centre_distance/2', 0, -1),
    operation: 'cut',
    body: 'housing',
  }),
  feature('bore_b', 'cylinder', 'Driven shaft bore', {
    diameter: 'shaft+0.1',
    height: 9,
    position: at('centre_distance/2', 0, 'back-8'),
    operation: 'cut',
    body: 'housing',
  }),
  feature('ports', 'cylinder', 'Ports', {
    diameter: 'port',
    height: 'width+2',
    position: at(0, '-width/2-1', 'back+gear_width/2'),
    direction: [0, 1, 0],
    operation: 'cut',
    body: 'housing',
  }),
  feature('threads', 'hole', 'M6 threads', {
    face: { feature: 'housing', normal: '+Z', extreme: '+Z' },
    positions: corners.map(([, x, y]) => screwAt(x, y)),
    origin: 'world',
    size: 'M6',
    fit: 'tapped',
    depth: 20,
    body: 'housing',
  }),
  feature('cover', 'box', 'Cover', {
    length: 'length',
    width: 'width',
    height: 'cover_thickness',
    position: at(0, 0, 'top'),
    operation: 'new',
  }),
  feature('cover_holes', 'hole', 'M6 clearance', {
    face: { feature: 'cover', normal: '+Z', extreme: '+Z' },
    positions: corners.map(([, x, y]) => screwAt(x, y)),
    origin: 'world',
    size: 'M6',
    fit: 'clearance',
    body: 'cover',
  }),
  ...[
    ['a', -1],
    ['b', 1],
  ].flatMap(([k, s]) => [
    feature(`cover_bore_${k}`, 'cylinder', `Cover bore ${k}`, {
      diameter: 'shaft+0.1',
      height: 7,
      position: at(`${s}*centre_distance/2`, 0, 'top-1'),
      operation: 'cut',
      body: 'cover',
    }),
    feature(`gear_${k}`, 'gear', k === 'a' ? 'Drive gear' : 'Driven gear', {
      module: 'gear_module',
      teeth: 'teeth',
      width: 'gear_width-0.1',
      backlash: 0.1,
      position: at(`${s}*centre_distance/2`, 0, 'back+0.05'),
      rotation: k === 'a' ? 0 : '180/teeth',
      operation: 'new',
    }),
    feature(`shaft_${k}`, 'cylinder', `Shaft ${k}`, {
      diameter: 'shaft',
      height: k === 'a' ? 'top+5+30' : 'gear_width+12',
      position: at(`${s}*centre_distance/2`, 0, k === 'a' ? -30 : 'back-7'),
      operation: 'join',
      body: `gear_${k}`,
    }),
  ]),
  feature('screw', 'cylinder', 'M6 screw', {
    diameter: 'screw_diameter',
    height: 'screw_length',
    position: at(0, 0, '-screw_length'),
    operation: 'new',
  }),
  feature('screw_head', 'cylinder', 'Screw head', {
    diameter: 10,
    height: 6,
    operation: 'join',
    body: 'screw',
  }),
  ...[
    ['housing', 'aluminium_6061_t6', '#9fb0b8'],
    ['cover', 'aluminium_6061_t6', '#c3a878'],
    ['gear_a', 'steel_c45', '#7f8c6f'],
    ['gear_b', 'steel_c45', '#8f7f6f'],
    ['screw', 'steel_c45', '#555b60'],
  ].map(([id, material, color]) => ({ op: 'set_body', body: { id, material, color } })),
  ...['housing', 'cover', 'gear_a', 'gear_b'].map((id) => ({
    op: 'set_instance',
    instance: { id, body: id },
  })),
  ...corners.map(([k, x, y]) => ({
    op: 'set_instance',
    instance: {
      id: `screw_${k}`,
      body: 'screw',
      name: `Screw ${k}`,
      position: [...screwAt(x, y), 'top+cover_thickness'],
    },
  })),
  ...corners.map(([k]) => ({ op: 'allow_overlap', a: 'housing', b: `screw_${k}` })),
  {
    op: 'set_check',
    check: {
      id: 'thread_engagement',
      name: 'Screws hold enough thread',
      expression: 'screw_length - cover_thickness >= 1.5*screw_diameter',
      source: 'Rule of thumb for aluminium: 1.5 x diameter',
    },
  },
  {
    op: 'set_check',
    check: {
      id: 'gear_gap',
      name: 'Gears do not rub the housing',
      expression: 'gap(gear_a, housing) > 0',
      source: 'Running clearance',
    },
  },
  {
    op: 'set_study',
    study: {
      id: 'pressure',
      name: 'Housing at 5 MPa',
      type: 'static',
      quality: 'fast',
      parts: ['housing'],
      fixtures: [{ type: 'fixed', part: 'housing', faces: [{ feature: 'housing', normal: '-Z' }] }],
      loads: [
        {
          type: 'pressure',
          part: 'housing',
          faces: [{ feature: 'cavity_a' }, { feature: 'cavity_b' }],
          value: 5,
        },
      ],
      limits: { safetyFactor: 2 },
    },
  },
];
const wrong = structuredClone(PUMP);
wrong.find((o) => o.feature?.id === 'cavity_a').feature.inputs.radius = 5;
// Each script is the list of tool calls the stand-in model makes for one request.
const SCRIPTS = [
  ...VERSION_SCRIPTS,
  ['connection_check', () => [['connection_check', { value: 'ready' }]]],
  [
    'gear pump',
    () => [
      ['edit_design', { operations: wrong }],
      ['edit_design', { operations: PUMP }],
      ['inspect_geometry', { body: 'housing', feature: 'cavity_a' }],
      [
        'finish',
        {
          message:
            'I built a gear pump with a housing, cover, two gears with shafts and four M6 screws.\n\n- Displacement gears: module 3, 14 teeth\n- I assumed a 5 MPa working pressure for the study. Please confirm it.',
        },
      ],
    ],
  ],
  [
    'thicker cover',
    () => [
      [
        'edit_design',
        {
          operations: [{ op: 'set_parameter', parameter: { name: 'cover_thickness', value: 18 } }],
        },
      ],
      [
        'edit_design',
        {
          operations: [
            {
              op: 'set_parameter',
              parameter: { name: 'screw_length', value: 'cover_thickness + 2.5*screw_diameter' },
            },
          ],
        },
      ],
      [
        'finish',
        {
          message:
            'The cover is now 18 mm. That left only 7 mm of thread, so I also made the screws 33 mm. Their length now follows the cover thickness.',
        },
      ],
    ],
  ],
  [
    'old drawings',
    (request) => [
      ...JSON.parse(request.split('<current_design>')[1].split('</current_design>')[0])
        .uploads.filter((u) => ['pdf', 'image'].includes(u.kind))
        .map((u) => ['read_upload', { file: u.file }]),
      ['finish', { message: 'I read both drawings.' }],
    ],
  ],
  [
    'Crowd plate',
    (request) => {
      const [, length, width] = request.match(/Crowd plate (\d+) by (\d+)/).map(Number);
      const plate = { length, width, height: 5, position: at(0, 0, 50), operation: 'new' };
      return [
        ['edit_design', { operations: [feature('plate', 'box', 'Plate', plate)] }],
        ['finish', { message: `The plate is ${length} by ${width} mm.` }],
      ];
    },
  ],
];
/** A one-page PDF with real text, as a CAD program would print it. */
function drawingPdf(lines) {
  const text = `BT /F1 14 Tf 72 700 Td ${lines.map((l) => `(${l}) Tj 0 -20 Td`).join(' ')} ET`;
  const objects = [
    '<</Type/Catalog/Pages 2 0 R>>',
    '<</Type/Pages/Kids[3 0 R]/Count 1>>',
    '<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
    `<</Length ${text.length}>>stream\n${text}\nendstream`,
    '<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
  ];
  let out = '%PDF-1.4\n';
  const places = objects.map((o, i) => {
    const start = out.length;
    out += `${i + 1} 0 obj${o}endobj\n`;
    return `${String(start).padStart(10, '0')} 00000 n \n`;
  });
  return Buffer.from(
    `${out}xref\n0 6\n0000000000 65535 f \n${places.join('')}trailer<</Size 6/Root 1 0 R>>\nstartxref\n${out.length}\n%%EOF`,
  );
}
/** A plain grey picture. */
function picturePng(size = 32) {
  const chunk = (type, data) => {
    const body = Buffer.concat([Buffer.from(type), data]),
      around = Buffer.alloc(8);
    around.writeUInt32BE(data.length, 0);
    around.writeUInt32BE(crc32(body), 4);
    return Buffer.concat([around.subarray(0, 4), body, around.subarray(4)]);
  };
  const head = Buffer.alloc(13);
  head.writeUInt32BE(size, 0);
  head.writeUInt32BE(size, 4);
  head[8] = 8;
  const rows = Buffer.concat(
    Array.from({ length: size }, () => Buffer.concat([Buffer.from([0]), Buffer.alloc(size, 128)])),
  );
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    chunk('IHDR', head),
    chunk('IDAT', deflateSync(rows)),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}
function startModel() {
  const seen = [];
  // Counts like a caching provider: only text that is the same from the very start is reused.
  let before = [];
  const usageOf = (text) => {
    const now = JSON.parse(text).messages.map((m) => JSON.stringify(m));
    const same = now.findIndex((m, i) => m !== before[i]);
    const size = (list) => Math.round(list.join('').length / 4);
    const cached = size(now.slice(0, same < 0 ? now.length : same));
    before = now;
    return {
      prompt_tokens: size(now),
      completion_tokens: 1,
      total_tokens: size(now) + 1,
      prompt_tokens_details: { cached_tokens: cached },
    };
  };
  const server = createServer(async (request, response) => {
    let text = '';
    for await (const part of request) text += part;
    const { messages, model } = JSON.parse(text);
    const last = Math.max(
      0,
      messages.findLastIndex(
        (m) => m.role === 'user' && String(m.content).includes('<current_design>'),
      ),
    );
    const asked = JSON.stringify(messages[last].content).split('<current_design>')[0],
      turn = messages.slice(last).filter((m) => m.role === 'assistant').length;
    const calls = (SCRIPTS.find(([word]) => asked.includes(word)) ??
      SCRIPTS.find(([word]) => word === 'connection_check'))[1](messages[last].content);
    const [name, input] = calls[Math.min(turn, calls.length - 1)];
    seen.push({
      name,
      pictures: messages.filter(
        (m) =>
          Array.isArray(m.content) &&
          m.content.some((c) => c.image_url?.url.startsWith('data:image/png;base64,')),
      ).length,
      results: messages
        .slice(last)
        .filter((m) => m.role === 'tool')
        .map((m) => m.content),
    });
    response.writeHead(200, { 'Content-Type': 'application/json' }).end(
      JSON.stringify({
        id: `r${seen.length}`,
        object: 'chat.completion',
        model,
        created: 0,
        usage: usageOf(text),
        choices: [
          {
            index: 0,
            finish_reason: 'tool_calls',
            message: {
              role: 'assistant',
              content: null,
              tool_calls: [
                {
                  id: `call_${seen.length}`,
                  type: 'function',
                  function: { name, arguments: JSON.stringify(input) },
                },
              ],
            },
          },
        ],
      }),
    );
  });
  return new Promise((done) =>
    server.listen(
      Number(process.env.MODEL_PORT ?? 54330),
      process.env.FORMA_MODEL_HOST ? '0.0.0.0' : '127.0.0.1',
      () => done({ server, seen }),
    ),
  );
}

const jar = new Map();
async function call(route, body, method = body === undefined ? 'GET' : 'POST') {
  const response = await fetch(`${API}/api/${route}`, {
    method,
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
  if (!response.ok)
    throw Object.assign(new Error(`${route}: ${response.status} ${value.error ?? ''}`), {
      status: response.status,
    });
  return value;
}
let passed = 0;
function check(name, ok, detail = '') {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail === '' ? '' : `  [${detail}]`}`);
  if (ok) passed += 1;
  else process.exitCode = 1;
}
const refused = (promise) =>
  promise.then(
    () => 0,
    (e) => e.status,
  );

const { server, seen } = await startModel();
work: try {
  await call('auth/login', account);
  if (!process.argv.includes('--connected')) {
    await call('admin/models', {
      role: 'coordinator',
      provider: 'openai_compatible',
      baseUrl: `http://${MODEL_HOST}:${server.address().port}/v1`,
      modelId: 'scripted/stand-in',
      apiKeys: [],
      maxTokens: 16000,
      contextLength: 131072,
    });
    await call('admin/models/coordinator/test', {});
    await call('admin/models/coordinator/activate', {});
    check('private model without a key can be tested and activated', true);
  }

  if (process.argv.includes('--part=accounts')) {
    await accounts({ call, jar, check, refused, feature });
    console.log(`\n${passed} checks passed.`);
    break work;
  }
  if (process.argv.includes('--part=customers')) {
    await customers({ call, check, refused, feature, API, ORIGIN });
    console.log(`\n${passed} checks passed.`);
    break work;
  }
  if (process.argv.includes('--part=versions')) {
    await versions({ call, check, seen });
    console.log(`\n${passed} checks passed.`);
    break work;
  }
  const project = await call('projects', { name: 'Gear pump (local check)' }),
    base = `studio/${project.id ?? project.project.id}`;
  const run = async (route, body) => {
    const started = Date.now(),
      { job } = await call(`${base}/${route}`, body);
    for (;;) {
      const now = await call(`${base}/jobs/${job}`);
      if (!['queued', 'running'].includes(now.status))
        return { ...now, seconds: (Date.now() - started) / 1000 };
      await new Promise((r) => setTimeout(r, 200));
    }
  };
  const read = () => call(base);

  const only = process.argv.find((a) => a.startsWith('--part='))?.slice(7); // edit | files
  let job = await run('chat', { base: 0, message: 'Design a small gear pump' }),
    state = await read();
  check(
    'chat builds and saves a machine',
    job.status === 'done' && state.number === 1 && state.report?.ok,
    `${job.seconds.toFixed(1)} s, ${job.result?.message ?? ''}`,
  );
  const used = job.result?.usage ?? {};
  check(
    'the chat reuses text the model already read',
    used.cached > used.input / 2,
    `${Math.round((100 * used.cached) / used.input)}% of ${used.input} tokens from cache`,
  );
  if (!state.report) throw new Error(seen.at(-1)?.results.at(-1)?.slice(0, 1500) ?? 'no design');
  check(
    'the model was told about its mistake',
    seen.some((s) => s.results[0]?.includes("no input 'radius'")),
  );
  check(
    'all rules pass, no unwanted clash',
    state.report.checks.every((c) => c.status === 'passed') &&
      state.report.interference.status === 'passed',
    JSON.stringify([
      state.report.checks.map((c) => [c.id, c.status, c.actual]),
      state.report.interference.clashes.filter((c) => !c.allowed),
    ]),
  );
  check(
    'parts list counts the four screws',
    state.report.bom.find((b) => b.body === 'screw')?.quantity === 4,
    `${state.report.totalMassKg.toFixed(2)} kg`,
  );
  const glb = await fetch(state.view['preview.glb']),
    topology = await (await fetch(state.view['topology.json'])).json();
  check(
    '3D view files download',
    glb.ok && Object.keys(topology.instances).length === 8,
    `${(await glb.arrayBuffer()).byteLength} bytes`,
  );

  if (only !== 'files') {
    const thicker = [{ op: 'set_parameter', parameter: { name: 'cover_thickness', value: 18 } }];
    job = await run('edits', { base: 1, operations: thicker, preview: true });
    check(
      'preview shows the screws are now too short',
      job.result.changes?.newProblems.some((p) => p.id === 'thread_engagement'),
      `${job.seconds.toFixed(1)} s`,
    );
    check('preview saves nothing', (await read()).number === 1);
    job = await run('chat', { base: 1, message: 'I want a thicker cover, 18 mm' });
    state = await read();
    check(
      'chat fixes the side effect too',
      state.number === 2 &&
        state.report.parameters.screw_length === 33 &&
        state.report.checks.every((c) => c.status === 'passed'),
      `${job.seconds.toFixed(1)} s`,
    );
    await call(`${base}/open`, { base: 2, number: 1 });
    check('undo', (await read()).report.parameters.cover_thickness === 10);
    await call(`${base}/open`, { base: 1, number: 2 });
    check('redo', (await read()).report.parameters.cover_thickness === 18);
    check(
      'an edit on an old version is refused',
      (await refused(call(`${base}/edits`, { base: 1, operations: thicker }))) === 409,
    );
    check(
      'a wrong edit is refused',
      (await refused(
        call(`${base}/edits`, { base: 2, operations: [{ op: 'remove_feature', id: 'nothing' }] }),
      )) === 422,
    );

    job = await run('simulate', { base: 2, study: 'pressure' });
    const study = job.result.study;
    check(
      'simulation runs and is compared with its limit',
      job.status === 'done' && study?.limits.length === 1 && Boolean(job.links['study-view.json']),
      `${job.seconds.toFixed(1)} s, ${study ? `${study.results.maxStressMPa?.toFixed(1)} MPa, factor ${study.results.safetyFactor?.toFixed(2)}, ${study.status}, ${JSON.stringify(study.reliable)}` : job.result.message}`,
    );

    const body = state.model.bodies[0].id;
    const ratio = { name: 'ratio', expression: 'screw_length / screw_diameter' };
    job = await run('edits', {
      base: 2,
      operations: [
        { op: 'set_body', body: { id: body, partNumber: 'SV-1', revision: 'A' } },
        { op: 'set_calculation', calculation: { id: 'thread', title: 'Thread', lines: [ratio] } },
      ],
      message: 'Part number and a calculation',
    });
    state = await read();
    check(
      'a calculation uses the parameters',
      job.status === 'done' && state.report.calculations?.[0].lines[0].value === 5.5,
      job.result?.message ?? '',
    );
    const sheet = (id, componentId) => ({
      id,
      componentId,
      title: id,
      autoDimensions: Boolean(componentId),
      includeBom: !componentId,
      views: [
        { id: 'front', kind: 'front' },
        { id: 'top', kind: 'top' },
      ],
    });
    job = await run('drawings', {
      base: state.number,
      sheets: [sheet('part', body), sheet('whole', null)],
    });
    state = await read();
    const drawn =
      job.status === 'done' && (await (await fetch(state.view['drawings.json'])).json());
    check(
      'drawings are made and can be downloaded',
      drawn &&
        drawn.sheets.every((s) => !s.issues.length) &&
        ['pdf', 'dxf', 'svg'].every((e) => state.view[`drawing-whole.${e}`]) &&
        drawn.sheets[0].dimensions.length > 3 &&
        drawn.sheets[1].primitives.some((p) => p.text === 'SV-1'),
      `${job.seconds.toFixed(1)} s ${job.result?.message ?? ''}`,
    );
  }
  if (only !== 'edit') {
    const base2 = state.number;
    const formats = ['step', 'step242', 'iges', 'brep', 'stl', '3mf', 'obj', 'glb', 'views_dxf'];
    job = await run('exports', { base: base2, formats });
    check(
      'every export opens again and matches',
      job.result.exports?.length === formats.length && job.result.exports.every((e) => e.ok),
      `${job.seconds.toFixed(1)} s, ${
        (job.result.exports ?? [])
          .filter((e) => !e.ok)
          .map((e) => `${e.name}: ${e.note}`)
          .join('; ') ||
        job.result.message ||
        'all'
      }`,
    );

    const mixed = await run('exports', { base: base2, formats: ['flat_dxf', 'step'] });
    check(
      'an unsuitable format does not cancel the others',
      mixed.status === 'done' &&
        !mixed.result.exports[0].name &&
        mixed.result.exports[1].ok &&
        Object.keys(mixed.links).length === 1,
      mixed.result.exports?.[0].note ?? mixed.result.message ?? '',
    );

    const send = async (name, bytes) => {
      const ticket = await call(`${base}/files`, { name, bytes: bytes.byteLength });
      const sent = await fetch(ticket.uploadUrl, { method: 'PUT', body: bytes });
      if (!sent.ok) throw new Error(`upload ${sent.status}`);
      const looked = await run(`files/${ticket.id}/inspect`, {});
      return { ...looked, stored: (await read()).files.find((f) => f.id === ticket.id) };
    };
    for (const kind of ['step', 'iges', 'brep', 'stl', '3mf', 'obj', 'glb', 'dxf']) {
      const name = Object.keys(job.links).find((n) =>
        n.endsWith(kind === 'iges' ? '.igs' : `.${kind}`),
      );
      const file = await send(
        name.replace('.igs', '.iges'),
        await (await fetch(job.links[name])).arrayBuffer(),
      );
      check(
        `upload ${kind}`,
        file.stored.summary?.usable === true,
        `${file.seconds.toFixed(1)} s, ${file.stored.summary?.kind}`,
      );
      if (kind !== 'step') continue;
      const imported = await run('edits', {
        base: base2,
        operations: [
          {
            op: 'add_feature',
            feature: {
              id: 'existing',
              type: 'import',
              name: 'Existing housing',
              inputs: { file: file.stored.stored_name, body_index: 1, operation: 'new' },
            },
          },
          {
            op: 'set_instance',
            instance: { id: 'existing', body: 'existing', position: [0, 160, 0] },
          },
        ],
        message: 'Added an existing design',
      });
      check(
        'an uploaded design becomes part of this one',
        imported.status === 'done' &&
          (await read()).number === base2 + 1 &&
          Boolean((await read()).report.bodies.existing),
        imported.result.message ?? `${imported.seconds.toFixed(1)} s`,
      );
      await call(`${base}/open`, { base: base2 + 1, number: base2 });
    }
    const page = await send('shaft.pdf', drawingPdf(['DRIVE SHAFT', 'DIA 25 h7', 'LENGTH 120'])),
      photo = await send('sketch.png', picturePng());
    check(
      'upload pdf',
      page.stored.summary?.usable === true && page.stored.summary.text[0].includes('DIA 25 h7'),
      `${page.seconds.toFixed(1)} s`,
    );
    check('upload picture', photo.stored.summary?.width === 32, `${photo.seconds.toFixed(1)} s`);
    if (!process.argv.includes('--connected')) {
      const talk = await run('chat', {
        base: (await read()).number,
        message: 'Look at my old drawings',
      });
      check(
        'the AI gets the text of the PDF and sees the picture',
        talk.status === 'done' &&
          seen.at(-1).results.some((t) => t.includes('DIA 25 h7')) &&
          seen.at(-1).pictures === 1,
        talk.result?.message ?? `${talk.seconds.toFixed(1)} s`,
      );
    }
    const broken = await send('broken.pdf', Buffer.from('this is not a pdf'));
    check(
      'a damaged PDF gives advice',
      broken.status === 'failed' && broken.result.message.includes('damaged'),
      broken.result.message,
    );
    check(
      'an unknown file type is refused with advice',
      (await refused(call(`${base}/files`, { name: 'part.sldprt', bytes: 10 }))) === 415,
    );
  }
  console.log(`\n${passed} checks passed. Project: ${ORIGIN}/studio/${base.slice(7)}`);
  if (process.argv.includes('--keep-model')) {
    console.log('The stand-in model keeps running. Press Ctrl+C to stop it.');
    await new Promise(() => {});
  }
} catch (error) {
  console.error('FAIL', error.message);
  process.exitCode = 1;
} finally {
  if (!process.argv.includes('--keep-model')) server.close();
}
