import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { randomUUID } from 'node:crypto';
import type { PGlite } from '@electric-sql/pglite';
import { openDatabase } from '../scripts/local/stack.mjs';

let db: PGlite;
const [boss, mate, other, third] = [randomUUID(), randomUUID(), randomUUID(), randomUUID()];
const one = async <T>(sql: string, values: unknown[] = []) => (await db.query<{ v: T }>(sql, values)).rows[0]?.v;
const signUp = (id: string, email: string, plan = 'trial') => one('select public.create_workspace($1,$2,$3,$4,$5) v', [id, email, 'Name', `Company of ${email}`, plan]);
const project = async (user: string, name = 'P') => (await db.query<{ id: string }>('select id from public.create_project($1,$2)', [user, name])).rows[0].id;
const start = (p: string, user: string, kind = 'evaluate') =>
  one<string>('select public.start_design_job($1,$2,$3,$4,$5) v', [p, user, kind, JSON.stringify({ base: 0, message: 'hi' }), 'test']);
const stop = (job: string) => db.query("update public.design_jobs set status='done' where id=$1", [job]);
const reserve = (job: string, input: number, token: number, tokens = 16000) =>
  one<{ id: number; tokens: number }>('select public.reserve_ai($1,$2,$3,$4,$5) v', [job, 'm', input, token, tokens]);
type State = { name: string; role: string; plan: { id: string }; used: { aiUsd: number; cadJobs: number; projects: number }; members: { id: string }[]; invites: { id: string }[] };
const state = (user: string) => one<State>('select public.workspace_state($1) v', [user]);
const plan = (user: string, name: string) => db.query('update public.workspaces set plan=$2 where id=public.workspace_of($1)', [user, name]);

beforeAll(async () => {
  db = await openDatabase(undefined as unknown as string);
  await db.query("insert into auth.users(id,email,password) values($1,'boss@x.test',''),($2,'mate@x.test',''),($3,'other@x.test',''),($4,'third@x.test','')", [boss, mate, other, third]);
}, 60000);
afterAll(() => db.close());

describe.sequential('workspaces and plans', () => {
  it('keeps the new tables and functions away from browsers', async () => {
    for (const role of ['authenticated', 'anon']) {
      await db.exec(`set role ${role}`);
      for (const table of ['plans', 'workspaces', 'workspace_members', 'workspace_invites', 'workspace_periods', 'ai_usage', 'ai_packs', 'ai_credits'])
        await expect(db.query(`select * from public.${table}`)).rejects.toThrow('permission denied');
      await expect(state(boss)).rejects.toThrow('permission denied');
      await expect(one('select public.settle_ai(1,0,0,0,0) v')).rejects.toThrow('permission denied');
      await expect(one("select public.set_subscription($1,'x','active',null,null) v", [boss])).rejects.toThrow('permission denied');
      await expect(one('select public.close_account($1,false) v', [boss])).rejects.toThrow('permission denied');
      await db.exec('reset role');
    }
  });
  it('gives a new account its own workspace once', async () => {
    await signUp(boss, 'boss@x.test');
    await signUp(other, 'other@x.test');
    await expect(signUp(boss, 'boss@x.test')).rejects.toThrow('ACCOUNT_EXISTS');
    expect(await state(boss)).toMatchObject({ role: 'owner', plan: { id: 'trial' }, used: { aiUsd: 0, cadJobs: 0, projects: 0 } });
  });
  it('shares projects inside a workspace and hides them from others', async () => {
    const invite = (hash: string, email = 'Mate@x.test', by = boss) => db.query('select public.invite_member($1,$2,$3)', [by, email, hash]);
    const join = (user: string, email: string, hash: string) => one('select public.join_workspace($1,$2,$3,$4) v', [user, email, 'Mate', hash]);
    await expect(invite('h')).rejects.toThrow('MEMBER_LIMIT');  // the trial is for one person
    await plan(boss, 'team');
    await invite('h');
    await expect(join(third, 'third@x.test', 'h')).rejects.toThrow('INVITE_INVALID');  // the link belongs to one address
    await join(mate, 'mate@x.test', 'h');
    await expect(join(mate, 'mate@x.test', 'h')).rejects.toThrow('INVITE_INVALID');  // and works once
    await expect(invite('x', 'z@x.test', mate)).rejects.toThrow('OWNER_ONLY');
    const p = await project(boss);
    const job = await start(p, mate);
    await stop(job!);
    await expect(start(p, other)).rejects.toThrow('NOT_FOUND');
    expect((await db.query('select * from public.project_for($1,$2)', [p, other])).rows).toEqual([]);
    expect((await db.query('select * from public.projects_for($1)', [mate])).rows).toHaveLength(1);
    await expect(db.query('select public.delete_project($1,$2)', [p, mate])).rejects.toThrow('NOT_FOUND');  // not theirs to delete
    await expect(db.query('select public.delete_project($1,$2)', [p, other])).rejects.toThrow('NOT_FOUND');
    const theirs = await project(mate, 'Made by mate');
    await db.query('select public.delete_project($1,$2)', [theirs, boss]);
    expect((await state(boss))!.members).toHaveLength(2);
  });
  it('takes access away when a person is removed, and gives nothing unlimited back', async () => {
    const p = (await db.query<{ id: string }>('select id from public.projects_for($1)', [boss])).rows[0].id;
    await expect(db.query('select public.remove_member($1,$2)', [mate, boss])).rejects.toThrow('NOT_FOUND');
    await expect(db.query('select public.remove_member($1,$2)', [other, mate])).rejects.toThrow('NOT_FOUND');
    await db.query('select public.remove_member($1,$2)', [boss, mate]);
    await expect(start(p, mate)).rejects.toThrow('NOT_FOUND');
    expect((await state(mate))!.plan.id).toBe('trial');
  });
  it('stops at the project and CAD limits, also after a project is deleted', async () => {
    for (let i = 0; i < 3; i++) await project(other, `P${i}`);
    await expect(project(other, 'One more')).rejects.toThrow('PROJECT_LIMIT');
    const [p, q] = (await db.query<{ id: string }>('select id from public.projects_for($1)', [other])).rows.map((r) => r.id);
    await db.query("update public.plans set cad_jobs=2 where id='trial'");
    await stop((await start(p, other))!);
    await stop((await start(p, other))!);
    await db.query('select public.delete_project($1,$2)', [p, other]);
    await expect(start(q, other)).rejects.toThrow('CAD_LIMIT');
    expect((await state(other))!.used).toMatchObject({ cadJobs: 2, projects: 2 });
    await db.query("update public.plans set cad_jobs=100 where id='trial'");
  });
  it('never lets reserved AI cost pass the limit', async () => {
    const p = (await db.query<{ id: string }>('select id from public.projects_for($1)', [other])).rows[0].id;
    const job = (await start(p, other, 'chat'))!;
    const first = (await reserve(job, 0.1, 0.00005))!;  // 0.10 + 16000 x 0.00005 = 0.90 of 1.00
    expect(first.tokens).toBe(16000);
    await expect(reserve(job, 0.05, 0.00005)).rejects.toThrow('AI_LIMIT');  // 0.05 left would give 1000 tokens
    await db.query('select public.settle_ai($1,$2,$3,$4,$5)', [first.id, 0.2, 1000, 0, 100]);
    await db.query('select public.settle_ai($1,$2,$3,$4,$5)', [first.id, 0, 0, 0, 0]);  // a second answer changes nothing
    expect(Number((await state(other))!.used.aiUsd)).toBeCloseTo(0.2);
    const second = (await reserve(job, 0.1, 0.0001))!;  // 0.70 left for the answer
    expect(second.tokens).toBe(7000);
    await stop(job);
    await expect(start(p, other, 'chat')).rejects.toThrow('AI_LIMIT');
    await stop((await start(p, other))!);  // work by hand continues
    await plan(other, 'maker');  // paying starts a fresh month
    const paid = (await start(p, other, 'chat'))!;
    expect((await reserve(paid, 0.1, 0.0001))!.tokens).toBe(16000);
    await stop(paid);
  });
  it('never stops a workspace without limits', async () => {
    const p = await project(mate);
    await plan(mate, 'internal');
    for (let i = 0; i < 2; i++) {
      const job = (await start(p, mate, 'chat'))!;
      const held = (await reserve(job, 500, 0.01))!;
      expect(held.tokens).toBe(16000);
      await db.query('select public.settle_ai($1,400,0,0,0)', [held.id]);
      await stop(job);
    }
    expect(Number((await state(mate))!.used.aiUsd)).toBe(800);
    await db.query('select public.delete_project($1,$2)', [p, mate]);
    await plan(mate, 'trial');
  });
  it('limits all free trials together', async () => {
    const p = await project(mate);
    const job = (await start(p, mate, 'chat'))!;
    await db.query(`update public.app_settings set settings=settings||'{"trialMonthlyUsd":1.1}'`);  // 1.00 is used by the other trial
    await expect(reserve(job, 0.05, 0.0001)).rejects.toThrow('TRIAL_POOL_EMPTY');
    await db.query(`update public.app_settings set settings=settings||'{"trialMonthlyUsd":5}'`);
    expect((await reserve(job, 0.05, 0.00001))!.tokens).toBe(16000);
    await stop(job);
  });
  it('stops a paused workspace', async () => {
    const p = (await db.query<{ id: string }>('select id from public.projects_for($1)', [mate])).rows[0].id;
    await db.query('update public.workspaces set active=false where id=public.workspace_of($1)', [mate]);
    await expect(start(p, mate)).rejects.toThrow('WORKSPACE_PAUSED');
    await expect(project(mate)).rejects.toThrow('WORKSPACE_PAUSED');
  });
});

describe.sequential('payments and leaving', () => {
  const [payer, helper, guest] = [randomUUID(), randomUUID(), randomUUID()];
  const usd = async (key: 'aiUsd' | 'extraAiUsd') => Number(((await state(payer))!.used as Record<string, number>)[key]);
  const home = () => one<string>('select public.workspace_of($1) v', [payer]);
  const pay = async (product: string | null, status: string | null, start: string | null) =>
    db.query('select public.set_subscription($1,$2,$3,$4,$5)', [await home(), product, status, start, start && `${start}T00:00:00Z`]);
  const credit = async (order: string, value: number, refunded = 0) => db.query('select public.add_ai_credit($1,$2,$3,$4)', [await home(), order, value, refunded]);
  let p = '';
  const chat = async (input: number) => {
    const job = (await start(p, payer, 'chat'))!;
    try { return (await reserve(job, input, 0, 0))!; } finally { await stop(job); }
  };
  const settle = (id: number, value: number) => db.query('select public.settle_ai($1,$2,0,0,0)', [id, value]);

  it('gives the bought plan, a fresh month from the day of payment, and nothing twice', async () => {
    await db.query("insert into auth.users(id,email,password) values($1,'payer@x.test',''),($2,'helper@x.test',''),($3,'guest@x.test','')", [payer, helper, guest]);
    await signUp(payer, 'payer@x.test');
    p = await project(payer);
    await db.query("update public.plans set product_id='prod_maker' where id='maker'");
    await expect(pay('prod_unknown', 'active', '2026-12-10')).rejects.toThrow('PRODUCT_UNKNOWN');
    await pay(null, null, null);  // no subscription: the trial stays
    expect((await state(payer))!.plan.id).toBe('trial');
    await pay('prod_maker', 'active', '2026-12-10');
    await settle((await chat(9)).id, 9);
    await pay('prod_maker', 'active', '2026-12-10');  // the same news again
    expect(await usd('aiUsd')).toBeCloseTo(9);
    await pay('prod_maker', 'active', '2027-01-10');  // the next month
    expect(await usd('aiUsd')).toBe(0);
  });
  it('uses the plan first and then the bought AI use, and gives back what was reserved too much', async () => {
    await credit('order_1', 5);
    await credit('order_1', 5);  // the same order again
    expect(await usd('extraAiUsd')).toBeCloseTo(5);
    const call = await chat(12);  // 10 from the plan, 2 bought
    expect(await usd('extraAiUsd')).toBeCloseTo(3);
    await settle(call.id, 11);
    expect([await usd('aiUsd'), await usd('extraAiUsd')]).toEqual([10, 4]);
    await expect(chat(4.5)).rejects.toThrow('AI_LIMIT');
    await credit('order_1', 5, 0.5);  // half of the order was paid back
    expect(await usd('extraAiUsd')).toBeCloseTo(1.5);
    await credit('order_1', 5, 1);  // more was used than is left: never below zero
    expect(await usd('extraAiUsd')).toBe(0);
    await expect(chat(0.1)).rejects.toThrow('AI_LIMIT');
    await credit('order_2', 3);
    await pay('prod_maker', 'active', '2027-02-10');  // what was bought stays in a new month
    expect([await usd('aiUsd'), await usd('extraAiUsd')]).toEqual([0, 2]);
  });
  it('stops the AI while a payment is missing, and keeps the designs open after the plan ends', async () => {
    await pay('prod_maker', 'past_due', '2027-03-10');
    await expect(chat(0.1)).rejects.toThrow('PAYMENT_DUE');
    await stop((await start(p, payer))!);
    await pay(null, null, null);
    expect((await state(payer))!.plan.id).toBe('ended');
    await stop((await start(p, payer, 'export'))!);
    await expect(project(payer)).rejects.toThrow('PROJECT_LIMIT');
    await settle((await chat(1)).id, 1);  // bought AI use still works
    await db.query("update public.workspaces set plan='team' where id=$1", [await home()]);  // chosen by the administrator
    await pay(null, null, null);
    expect((await state(payer))!.plan.id).toBe('team');
  });
  it('closes accounts without losing the work of others', async () => {
    const close = (user: string, check: boolean) => one<string>('select public.close_account($1,$2) v', [user, check]);
    for (const [user, email] of [[helper, 'helper@x.test'], [guest, 'guest@x.test']] as const) {
      await db.query('select public.invite_member($1,$2,$3)', [payer, email, email]);
      await one('select public.join_workspace($1,$2,$3,$4) v', [user, email, 'H', email]);
    }
    const theirs = await project(helper, 'Made by the helper');
    await stop((await start(theirs, helper))!);
    await expect(close(payer, true)).rejects.toThrow('WORKSPACE_HAS_PEOPLE');
    expect(await close(helper, true)).toBe('member');
    expect(await one('select owner_id v from public.projects where id=$1', [theirs])).toBe(helper);  // asking changes nothing
    await close(helper, false);
    expect(await one('select owner_id v from public.projects where id=$1', [theirs])).toBe(payer);
    expect(await one('select count(*)::int v from public.profiles where id=$1', [helper])).toBe(0);
    await close(guest, false);
    await pay('prod_maker', 'active', '2027-04-10');
    await expect(close(payer, true)).rejects.toThrow('PLAN_ACTIVE');
    await pay('prod_maker', 'ending', '2027-04-10');
    expect(await close(payer, true)).toBe('owner');
    const busy = (await start(p, payer))!;
    await expect(close(payer, true)).rejects.toThrow('PROJECT_BUSY');
    await stop(busy);
    await expect(close(payer, false)).rejects.toThrow('PROJECT_BUSY');  // projects are deleted first, together with their files
    const before = await one<number>('select count(*)::int v from public.ai_usage');
    for (const q of [p, theirs]) await db.query('select public.delete_project($1,$2)', [q, payer]);
    await close(payer, false);
    expect(await one('select count(*)::int v from public.workspaces where name=$1', ['Company of payer@x.test'])).toBe(0);
    expect(await one<number>('select count(*)::int v from public.ai_usage')).toBe(before);  // the shared trial count cannot be emptied
    await db.query('delete from auth.users where id=$1', [payer]);
  });
});
