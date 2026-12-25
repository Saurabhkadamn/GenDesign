// Part of smoke.mjs: a good version is never replaced by a worse one, and Stop keeps the work.
const thick = (value) => [
  'edit_design',
  { operations: [{ op: 'set_parameter', parameter: { name: 'thickness', value } }] },
];
export const VERSION_SCRIPTS = [
  [
    'Make a base plate',
    () => [
      [
        'edit_design',
        {
          operations: [
            { op: 'set_parameter', parameter: { name: 'thickness', value: 8 } },
            {
              op: 'add_feature',
              feature: {
                id: 'plate',
                type: 'box',
                name: 'Plate',
                inputs: { length: 80, width: 50, height: 'thickness' },
              },
            },
            { op: 'set_body', body: { id: 'plate', name: 'Base plate', material: 'steel_s235' } },
            {
              op: 'set_check',
              check: {
                id: 'stiff',
                name: 'Thick enough for the screws',
                expression: 'size_z(plate) >= 6',
              },
            },
          ],
        },
      ],
      ['finish', { message: 'The base plate is ready.' }],
    ],
  ],
  ['Save weight', () => [thick(3), ['finish', { message: 'The plate is 3 mm now.' }]]],
  [
    'Try some sizes',
    () => [
      thick(10),
      thick(2),
      ['restore_step', { step: 2 }],
      ['finish', { message: 'I kept the 10 mm plate.' }],
    ],
  ],
  ['Never finish', () => [thick(12), ...Array(300).fill(['inspect_geometry', { body: 'plate' }])]],
];

export async function versions({ call, check, seen }) {
  const project = await call('projects', { name: 'Versions (local check)' }),
    base = `studio/${project.id ?? project.project.id}`,
    read = () => call(base);
  const start = async (message) =>
    (await call(`${base}/chat`, { base: (await read()).number, message })).job;
  const end = async (job) => {
    for (;;) {
      const now = await call(`${base}/jobs/${job}`);
      if (!['queued', 'running'].includes(now.status)) return now;
      await new Promise((r) => setTimeout(r, 200));
    }
  };
  await call('admin/settings', { ...(await call('admin/settings')), taskUsd: 3 });
  await end(await start('Make a base plate'));
  let state = await read();
  check(
    'a version says that all its checks passed',
    state.number === 1 && state.history[0].verdict?.open.length === 0,
    JSON.stringify(state.history[0]?.verdict ?? state.messages.at(-1)),
  );

  await end(await start('Save weight'));
  state = await read();
  const kept = state.history.find((h) => h.number === 2);
  check(
    'a worse version is saved but not opened',
    state.number === 1 && kept?.verdict.opened === false && kept.verdict.why.length === 1,
    kept?.verdict.why[0],
  );
  check('the user is told why', state.messages.at(-1).content.includes('not opened'));
  check(
    'the assistant was told first',
    seen.some((s) => s.results.some((r) => r.includes('would be saved but not opened'))),
  );

  await end(await start('Try some sizes'));
  state = await read();
  check(
    'the assistant went back to a good step',
    state.report.parameters.thickness === 10 &&
      state.history.find((h) => h.number === state.number).verdict.opened,
    `version ${state.number}`,
  );
  check(
    'it was told that the design got worse',
    seen.some((s) => s.results.some((r) => JSON.parse(r).worseThanStep?.step === 2)),
  );

  const from = seen.length,
    job = await start('Never finish');
  while (seen.length < from + 4) await new Promise((r) => setTimeout(r, 100));
  await call(`${base}/jobs/${job}/cancel`, {});
  await end(job);
  state = await read();
  check(
    'Stop keeps the last working version',
    !state.active &&
      state.report.parameters.thickness === 12 &&
      state.messages.at(-1).content.includes('You stopped'),
    state.messages.at(-1).content,
  );
  const picture = await fetch(state.view['preview.glb']);
  check('its 3D view is there', picture.ok);
  // The money for one request: the work stops at the limit and the last working version stays.
  const settings = await call('admin/settings');
  await call('admin/settings', { ...settings, taskUsd: 0.5 });
  const before = seen.length,
    stopped = await end(await start('Never finish'));
  await call('admin/settings', { ...settings, taskUsd: 3 });
  state = await read();
  check(
    'a request stops at its money limit and keeps the work',
    stopped.status === 'done' &&
      seen.length - before < 60 &&
      state.report.parameters.thickness === 12,
    `${seen.length - before} calls: ${state.messages.at(-1).content}`,
  );
  await call(`${base}/open`, { base: state.number, number: 2 });
  state = await read();
  check(
    'a person can open the draft',
    state.number === 2 &&
      state.report.parameters.thickness === 3 &&
      (await fetch(state.view['preview.glb'])).ok,
    base.slice(7),
  );
}
