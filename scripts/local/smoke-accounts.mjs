// Sign-up, workspaces, plans and limits, as two new customers would meet them.
// Run it with: node scripts/local/smoke.mjs --part=accounts
// Its test people and projects stay in .forma-local, which holds nothing else but local test data.
import { randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const mail = () =>
  JSON.parse(readFileSync(path.resolve(import.meta.dirname, '../../.forma-local/mail.json')));

export async function accounts({ call, jar, check, refused, feature }) {
  const people = { admin: [...jar] };
  let who = 'admin';
  const as = (name) => {
    people[who] = [...jar];
    jar.clear();
    for (const pair of people[name] ?? []) jar.set(...pair);
    who = name;
  };
  const stamp = Date.now().toString(36);
  const [ada, bob] = ['ada', 'bob'].map((n) => ({
    email: `${n}-${stamp}@forma.test`,
    password: randomBytes(12).toString('hex'),
  }));
  const signUp = async (person, invite) => {
    as(person.email);
    await call('auth/signup', { ...person, invite });
    const { code } = mail();
    const other = code === '111111' ? '222222' : '111111';
    const wrong = await refused(call('auth/verify', { email: person.email, code: other }));
    await call('auth/verify', { email: person.email, code });
    return wrong;
  };
  const wait = async (base, job) => {
    for (;;) {
      const now = await call(`${base}/jobs/${job}`);
      if (!['queued', 'running'].includes(now.status)) return now;
      await new Promise((r) => setTimeout(r, 200));
    }
  };
  const before = await call('admin/settings');
  const theirs = await call('projects', { name: 'Private to the administrator' });
  try {
    await call('admin/settings', { ...before, signupsOpen: false });
    as('stranger');
    check('closed sign-up refuses a stranger', (await refused(call('auth/signup', ada))) === 403);
    as('admin');
    await call('admin/settings', {
      ...before,
      signupsOpen: true,
      trialMonthlyUsd: 1000,
      aiPrices: { 'scripted/stand-in': { input: 8, cached: 8, output: 20 } },
    });
    check('a wrong code is refused', (await signUp(ada)) === 400);
    check(
      'a confirmed person is asked for a workspace name first',
      (await call('session')).setup?.email === ada.email &&
        (await refused(call('projects'))) === 403,
    );
    await call('auth/workspace', { name: 'Ada', company: 'Ada Pumps' });
    let mine = await call('workspace');
    check(
      'a new customer gets the free trial and no projects',
      mine.plan.id === 'trial' && mine.role === 'owner' && !(await call('projects')).length,
    );
    check(
      "another customer's project stays hidden",
      (await refused(call(`studio/${theirs.id}`))) === 404,
    );
    check('a customer is not an administrator', (await refused(call('admin/workspaces'))) === 403);

    const first = await call('projects', { name: 'Pump' }),
      base = `studio/${first.id}`;
    let answer = '';
    for (let i = 0; i < 12 && !answer.includes('AI use is finished'); i += 1) {
      const number = (await call(base)).number;
      answer = await call(`${base}/chat`, { base: number, message: 'Design a small gear pump' })
        .then(({ job }) => wait(base, job))
        .then((job) => job.result?.message ?? '')
        .catch((e) => e.message);
    }
    mine = await call('workspace');
    check(
      'the AI stops before the money of the plan is used up',
      answer.includes('AI use is finished') && mine.used.aiUsd <= 1 && mine.used.aiUsd > 0.3,
      `$${Number(mine.used.aiUsd).toFixed(3)} of $1. ${answer}`,
    );
    const at = (await call(base)).number;
    const edit = await call(`${base}/edits`, {
      base: at,
      message: 'By hand',
      operations: [
        feature(`plate_${stamp}`, 'box', 'Plate', {
          length: 20,
          width: 20,
          height: 5,
          position: [0, 0, 200],
          operation: 'new',
        }),
      ],
    });
    check(
      'editing by hand still works after that',
      (await wait(base, edit.job)).status === 'done' && (await call(base)).number === at + 1,
    );
    check(
      'the older chat engine cannot be used to pass the limit',
      (await refused(call(`projects/${first.id}/chat`, {}))) === 403,
    );
    await call('projects', { name: 'Two' });
    await call('projects', { name: 'Three' });
    check(
      'the fourth trial project is refused',
      (await refused(call('projects', { name: 'Four' }))) === 402,
    );
    check(
      'the trial is for one person',
      (await refused(call('workspace/invites', { email: bob.email }))) === 402,
    );

    as('admin');
    const { workspaces } = await call('admin/workspaces');
    const row = workspaces.find((w) => w.owner === ada.email);
    await call(`admin/workspaces/${row.id}`, { plan: 'team' });
    as(ada.email);
    const { link } = await call('workspace/invites', { email: bob.email }),
      invite = new URL(link).searchParams.get('invite');
    await signUp(bob, invite);
    await call('auth/workspace', { name: 'Bob', invite });
    check(
      'an invited person works in the shared projects',
      (await call('projects')).length === 3 && (await call(base)).number === at + 1,
    );
    check(
      'an invited person cannot invite others',
      (await refused(call('workspace/invites', { email: 'x@forma.test' }))) === 403,
    );

    as(ada.email);
    await call('auth/recover', { email: ada.email });
    const changed = randomBytes(12).toString('hex');
    await call('auth/reset', { email: ada.email, code: mail().code, password: changed });
    jar.clear();
    check(
      'a forgotten password can be changed, and the old one stops working',
      (await refused(call('auth/login', ada))) === 401 &&
        (await call('auth/login', { ...ada, password: changed })).profile?.email === ada.email,
    );
    as('admin');
    await call(`admin/workspaces/${row.id}`, { active: false });
    as(ada.email);
    check(
      'a paused workspace can look but not work',
      (await call(base)).number === at + 1 &&
        (await refused(call(`${base}/chat`, { base: at + 1, message: 'hi' }))) === 403,
    );
  } finally {
    as('admin');
    await call('admin/settings', before);
  }
}
