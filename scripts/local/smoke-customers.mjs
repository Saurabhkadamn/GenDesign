// Paying, leaving, the daily tasks, and several customers at work at the same moment.
// Run it with: node scripts/local/smoke.mjs --part=customers
import { randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const mail = () =>
  JSON.parse(readFileSync(path.resolve(import.meta.dirname, '../../.forma-local/mail.json')));

/** One browser: its own cookies, and nothing shared with the others. */
function browser(API, ORIGIN) {
  const jar = new Map();
  return async (route, body, method = body === undefined ? 'GET' : 'POST') => {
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
  };
}

export async function customers({ call: admin, check, refused, feature, API, ORIGIN }) {
  const stamp = Date.now().toString(36);
  const join = async (name, invite) => {
    const call = browser(API, ORIGIN),
      email = `${name}-${stamp}@forma.test`;
    await call('auth/signup', { email, password: randomBytes(12).toString('hex'), invite });
    await call('auth/verify', { email, code: mail().code });
    await call('auth/workspace', { name, company: `${name} Ltd`, invite });
    return { call, email };
  };
  const finish = async (call, base, job) => {
    for (;;) {
      const now = await call(`${base}/jobs/${job}`);
      if (!['queued', 'running'].includes(now.status)) return now;
      await new Promise((r) => setTimeout(r, 200));
    }
  };
  const chat = async (call, base, message) => {
    const { job } = await call(`${base}/chat`, { base: (await call(base)).number, message });
    return finish(call, base, job);
  };
  /** Presses a button on a page of the payment company. */
  const press = async (url, what) => {
    const answer = await fetch(url, {
      method: 'POST',
      redirect: 'manual',
      body: new URLSearchParams(what ? { do: what } : {}),
    });
    return answer.headers.get('location');
  };

  const before = await admin('admin/settings');
  const { plans, packs } = await admin('admin/workspaces');
  try {
    await admin('admin/settings', { ...before, signupsOpen: true, trialMonthlyUsd: 1000 });
    // ---- paying ----
    const ids = { maker: 'prod_maker', team: 'prod_team' };
    const save = (plan, product_id) => {
      const { id, ...data } = { ...plan, product_id };
      for (const fixed of ['renews', 'sort']) delete data[fixed];
      return admin(`admin/plans/${id}`, data);
    };
    for (const plan of plans.filter((p) => ids[p.id])) await save(plan, ids[plan.id]);
    for (const { id, ...pack } of packs)
      await admin(`admin/packs/${id}`, { ...pack, product_id: 'prod_extra' });
    const options = await browser(API, ORIGIN)('auth/options');
    check(
      'visitors see the prices, and not what the AI costs us',
      options.plans.length === 3 && !JSON.stringify(options).includes('ai_usd'),
    );

    const { call: cara, email } = await join('cara');
    const mine = () => cara('workspace');
    const buy = async (kind, id) => (await cara('workspace/checkout', { kind, id })).url;
    check('extra AI use is not sold in the trial', (await refused(buy('pack', 'extra'))) === 409);
    const back = await press(await buy('plan', 'maker'));
    let now = await mine();
    check(
      'paying changes the plan by itself',
      back.includes('paid=plan') && now.plan.id === 'maker' && now.payment === 'active',
    );
    await press(await buy('pack', 'extra'));
    check('extra AI use arrives after paying', (await mine()).used.extraAiUsd === 10);
    const portal = (await cara('workspace/payment', {})).url;
    check('a plan change does not start a second subscription', (await buy('plan', 'team')) === portal);
    await press(portal, 'change');
    check('changing the plan on the payment page works', (await mine()).plan.id === 'team');

    const pump = await cara('projects', { name: 'Paid work' }),
      base = `studio/${pump.id}`;
    await press(portal, 'fail');
    const stopped = await refused(cara(`${base}/chat`, { base: 0, message: 'Crowd plate 31 by 17' }));
    const byHand = await cara(`${base}/edits`, {
      base: 0,
      message: 'By hand',
      operations: [feature('plate', 'box', 'Plate', { length: 20, width: 20, height: 5, operation: 'new' })],
    });
    check(
      'a failed payment stops the AI, and not the work by hand',
      stopped === 402 && (await finish(cara, base, byHand.job)).status === 'done',
    );
    await press(portal, 'repair');
    check('after a new card the AI works again', (await chat(cara, base, 'Crowd plate 31 by 17')).status === 'done');
    await press(portal, 'refund');
    check('a refund takes the extra AI use back', (await mine()).used.extraAiUsd === 0);
    const close = () => cara('account', { email }, 'DELETE');
    check('an account with a running plan is not deleted', (await refused(close())) === 409);
    await press(portal, 'cancel');
    now = await mine();
    check(
      'a cancelled plan stays until the paid month ends',
      now.plan.id === 'team' && now.payment === 'ending' && now.paidUntil !== null,
    );
    await press(portal, 'end');
    const shown = await cara(base);
    const out = await cara(`${base}/exports`, { base: shown.number, formats: ['step'] });
    check(
      'after the plan ends, designs still open and export',
      (await mine()).plan.id === 'ended' && (await finish(cara, base, out.job)).status === 'done',
    );
    check(
      'a message that Polar did not sign is refused',
      (await refused(browser(API, ORIGIN)('payments/webhook', { type: 'order.paid', data: {} }))) === 403,
    );

    // ---- leaving ----
    check('leaving needs the right email address', (await refused(cara('account', { email: 'x@forma.test' }, 'DELETE'))) === 400);
    await close();
    check(
      'a deleted account is gone, with its workspace and designs',
      !(await cara('session')).profile &&
        !(await admin('admin/workspaces')).workspaces.some((w) => w.owner === email) &&
        (await refused(admin(base))) === 404,
    );

    // ---- every day ----
    const secret = { headers: { Authorization: 'Bearer local-daily-tasks' } };
    const daily = await (await fetch(`${API}/api/maintenance/daily`, secret)).json();
    const health = await admin('admin/health');
    const file = await fetch(health.backups[0].url);
    check(
      'the daily tasks run, and the backup can be downloaded by the administrator only',
      Object.values(daily).every((v) => v !== 'failed') &&
        file.ok &&
        (await file.arrayBuffer()).byteLength === daily.backup.bytes &&
        (await refused(browser(API, ORIGIN)('admin/health'))) === 401,
      JSON.stringify(daily),
    );

    // ---- several people at once ----
    const people = [];
    for (const name of ['dan', 'eve', 'fay', 'gus', 'hal']) people.push(await join(name)); // one after another: the test reads one mailbox
    const started = Date.now();
    const work = await Promise.all(
      people.map(async ({ call }, i) => {
        const project = await call('projects', { name: `Plate ${i}` }),
          home = `studio/${project.id}`,
          size = 40 + i;
        const first = await chat(call, home, `Crowd plate ${size} by 20`);
        const { number } = await call(home);
        const edit = await call(`${home}/edits`, {
          base: number,
          message: 'By hand',
          operations: [
            feature('pin', 'cylinder', 'Pin', { diameter: 4, height: 9, position: [100, 0, 0], operation: 'new' }),
          ],
        });
        const second = await finish(call, home, edit.job);
        const end = await call(home);
        const box = end.model.features.find((f) => f.id === 'plate');
        return {
          home,
          ok: first.status === 'done' && second.status === 'done' && box.inputs.length === size && end.model.features.length === 2,
        };
      }),
    );
    check(
      'five customers design at the same moment, each gets their own design',
      work.every((w) => w.ok),
      `${((Date.now() - started) / 1000).toFixed(1)} s for 10 builds on one CAD worker`,
    );
    const seen = await Promise.all(people.map(({ call }, i) => refused(call(work[(i + 1) % 5].home))));
    check('nobody can open the design of another customer', seen.every((s) => s === 404));

    const [dan, eve] = people,
      at = (await dan.call(work[0].home)).number;
    const change = (height) => ({
      base: at,
      message: `Height ${height}`,
      operations: [{ op: 'update_feature', id: 'pin', inputs: { height } }],
    });
    const tries = await Promise.allSettled([11, 12, 13].map((h) => dan.call(`${work[0].home}/edits`, change(h))));
    const won = tries.filter((t) => t.status === 'fulfilled');
    await finish(dan.call, work[0].home, won[0].value.job);
    check(
      'three changes to one design at the same moment: one is made, the others are told',
      won.length === 1 && tries.filter((t) => t.reason?.status === 409).length === 2 && (await dan.call(work[0].home)).number === at + 1,
    );
    const made = await Promise.allSettled(Array.from({ length: 5 }, (_, i) => eve.call('projects', { name: `Extra ${i}` })));
    check(
      'five new projects at the same moment do not pass the limit of three',
      made.filter((m) => m.status === 'fulfilled').length === 2 && (await eve.call('projects')).length === 3,
    );
  } finally {
    await admin('admin/settings', before);
  }
}
