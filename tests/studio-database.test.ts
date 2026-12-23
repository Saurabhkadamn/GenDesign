import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { randomUUID } from 'node:crypto';
import type { PGlite } from '@electric-sql/pglite';
import { openDatabase } from '../scripts/local/stack.mjs';

let db: PGlite;
const alice = randomUUID(), bob = randomUUID(), project = randomUUID();
const start = (kind: string, request: object, owner = alice) =>
  db.query<{ id: string }>('select public.start_design_job($1,$2,$3,$4,$5) id', [project, owner, kind, JSON.stringify(request), 'test']).then((r) => r.rows[0].id);
const claim = (job: string, worker = 'w1') =>
  db.query<{ ok: boolean }>('select public.claim_design_job($1,$2,$3) ok', [job, worker, 'test']).then((r) => r.rows[0].ok);
const revision = { author: 'user', message: 'Edit', model: { features: [] }, report: { ok: true }, files: {} };
const finish = (job: string, value: object | null, worker = 'w1', reply: string | null = null) =>
  db.query<{ n: number }>('select public.finish_design_job($1,$2,$3,$4,$5,$6) n', [job, worker, 'done', '{}', value && JSON.stringify(value), reply]).then((r) => r.rows[0].n);

beforeAll(async () => {
  db = await openDatabase(undefined as unknown as string);
  await db.query("insert into auth.users(id,email,password) values($1,'a@x.test',''),($2,'b@x.test','')", [alice, bob]);
  await db.query("insert into public.profiles(id,email,must_change_password) values($1,'a@x.test',false),($2,'b@x.test',false)", [alice, bob]);
  await db.query("insert into public.projects(id,owner_id,name) values($1,$2,'Pump')", [project, alice]);
}, 60000);
afterAll(() => db.close());

describe.sequential('design studio database', () => {
  it('applies every project migration and keeps the new tables away from browsers', async () => {
    const rows = await db.query<{ relname: string; relrowsecurity: boolean }>(
      "select relname,relrowsecurity from pg_class where relnamespace='public'::regnamespace and relkind='r'");
    expect(rows.rows.filter((r) => !r.relrowsecurity)).toEqual([]);
    await db.exec('set role authenticated');
    for (const table of ['designs', 'design_revisions', 'design_files', 'design_jobs', 'design_messages'])
      await expect(db.query(`select * from public.${table}`)).rejects.toThrow('permission denied');
    await expect(start('evaluate', { base: 0 })).rejects.toThrow('permission denied');
    await db.exec('reset role');
  });
  it('allows one job at a time, only for the owner and the open revision', async () => {
    await expect(start('evaluate', { base: 0 }, bob)).rejects.toThrow('NOT_FOUND');
    await expect(start('evaluate', { base: 3 })).rejects.toThrow('STALE_REVISION');
    const job = await start('evaluate', { base: 0 });
    await expect(start('chat', { base: 0, message: 'hi' })).rejects.toThrow('STUDIO_BUSY');
    expect(await claim(job)).toBe(true);
    expect(await claim(job, 'w2')).toBe(false);
    expect(await finish(job, revision, 'w2')).toBeNull();
    expect(await finish(job, revision)).toBe(1);
  });
  it('keeps every revision when the user undoes and edits again', async () => {
    const second = await start('evaluate', { base: 1 });
    await claim(second);
    expect(await finish(second, revision)).toBe(2);
    await db.query('select public.open_design_revision($1,$2,$3,$4)', [project, alice, 2, 1]);
    await expect(db.query('select public.open_design_revision($1,$2,$3,$4)', [project, alice, 2, 1])).rejects.toThrow('STALE_REVISION');
    const third = await start('chat', { base: 1, message: 'Make it wider' });
    await claim(third);
    expect(await finish(third, revision, 'w1', 'Done')).toBe(3);
    const rows = await db.query('select number,parent_number from public.design_revisions order by number');
    expect(rows.rows).toEqual([{ number: 1, parent_number: 0 }, { number: 2, parent_number: 1 }, { number: 3, parent_number: 1 }]);
    const talk = await db.query<{ role: string }>('select role from public.design_messages order by id');
    expect(talk.rows.map((r) => r.role)).toEqual(['user', 'assistant']);
  });
  it('ignores the result of a stopped job and takes over an abandoned one', async () => {
    const job = await start('evaluate', { base: 3 });
    await claim(job);
    await db.query("update public.design_jobs set lease_until=now()-interval '1 minute' where id=$1", [job]);
    expect(await claim(job, 'w2')).toBe(true);
    await db.query("update public.design_jobs set status='cancelled' where id=$1", [job]);
    expect(await finish(job, revision, 'w2')).toBeNull();
    expect((await db.query('select current_number from public.designs')).rows).toEqual([{ current_number: 3 }]);
  });
});

describe('token use', () => {
  it('is added up per model and hidden from browsers', async () => {
    const job = randomUUID();
    await db.query(`insert into public.design_jobs(id,project_id,owner_id,kind,status,environment,base_number,request,result)
      select $1,project_id,owner_id,'chat','done','test',base_number,'{}','{"usage":{"model":"m","input":100,"cached":60,"written":20,"output":5,"cost":0.5}}'
      from public.design_jobs limit 1`, [job]);
    const rows = (await db.query<{ u: unknown }>('select public.studio_usage(30) u')).rows[0].u;
    expect(rows).toEqual([{ model: 'm', chats: 1, input: 100, cached: 60, written: 20, output: 5, cost: 0.5 }]);
    await db.exec('set role authenticated');
    await expect(db.query('select public.studio_usage(30)')).rejects.toThrow('permission denied');
    await db.exec('reset role');
  });
});

describe('deleting a project', () => {
  const remove = (id: string, owner: string) => db.query<{ box: string | null }>('select public.delete_project($1,$2) box', [id, owner]).then((r) => r.rows[0].box);
  const links = () => db.query<{ t: string; c: string }>(`select c.conrelid::regclass::text t, a.attname c from pg_constraint c join pg_attribute a on a.attrelid=c.conrelid and a.attnum=c.conkey[1]
    where c.contype='f' and c.confrelid in ('public.projects'::regclass,'public.runs'::regclass)`).then((r) => r.rows);
  it('removes everything of that project and nothing of another one', async () => {
    const [gone, kept] = [randomUUID(), randomUUID()], runs = [randomUUID(), randomUUID()], revisions = [randomUUID(), randomUUID()];
    await db.exec('create table if not exists public.checkpoints(thread_id text); create table if not exists public.checkpoint_blobs(thread_id text); create table if not exists public.checkpoint_writes(thread_id text);');
    for (const [i, id] of [gone, kept].entries()) {
      await db.query("insert into public.projects(id,owner_id,name) values($1,$2,'P')", [id, alice]);
      await db.query("insert into public.runs(id,project_id,owner_id,status,message,idempotency_key) values($1,$2,$3,'succeeded','m',$4)", [runs[i], id, alice, randomUUID()]);
      await db.query("insert into public.messages(project_id,run_id,role,content) values($1,$2,'user','hello')", [id, runs[i]]);
      await db.query("insert into public.revisions(id,project_id,run_id,ordinal,summary,manifest) values($1,$2,$3,1,'s','{}')", [revisions[i], id, runs[i]]);
      await db.query('update public.projects set current_revision_id=$1 where id=$2', [revisions[i], id]);
      await db.query('update public.runs set base_revision_id=$1 where id=$2', [revisions[i], runs[i]]);
      await db.query("insert into public.feedback(project_id,revision_id,run_id,owner_id,content) values($1,$2,$3,$4,'c')", [id, revisions[i], runs[i], alice]);
      await db.query("insert into public.designs(project_id,sandbox) values($1,'box')", [id]);
      await db.query('insert into public.checkpoints values($1)', [runs[i]]);
    }
    await expect(remove(gone, bob)).rejects.toThrow('NOT_FOUND');
    await db.query("insert into public.design_jobs(project_id,owner_id,kind,status,environment,base_number,request) values($1,$2,'evaluate','running','test',0,'{}')", [gone, alice]);
    await expect(remove(gone, alice)).rejects.toThrow('PROJECT_BUSY');
    await db.query("update public.design_jobs set status='done' where project_id=$1", [gone]);
    expect(await remove(gone, alice)).toBe('box');
    expect((await db.query('select id from public.projects where id=any($1)', [[gone, kept]])).rows).toEqual([{ id: kept }]);
    for (const { t, c } of await links())
      expect((await db.query(`select 1 from ${t} where ${c}::text=any($1)`, [[gone, runs[0]]])).rows, `${t}.${c}`).toEqual([]);
    expect((await db.query('select * from public.checkpoints')).rows).toEqual([{ thread_id: runs[1] }]);
    expect((await db.query('select 1 from public.messages where project_id=$1', [kept])).rows.length).toBe(1);
    await db.exec('set role authenticated');
    await expect(remove(kept, alice)).rejects.toThrow('permission denied');
    await db.exec('reset role');
  });
  it('covers every table that points to a project or a run', async () => {
    const text = (await db.query<{ s: string }>("select prosrc s from pg_proc where proname='delete_project'")).rows[0].s;
    const cascades = (await db.query<{ t: string }>("select conrelid::regclass::text t from pg_constraint where contype='f' and confdeltype='c' and confrelid in ('public.projects'::regclass,'public.runs'::regclass)")).rows.map((r) => r.t);
    expect((await links()).map((r) => r.t).filter((t) => !cascades.includes(t) && !text.includes(`delete from public.${t} `))).toEqual([]);
  });
});
