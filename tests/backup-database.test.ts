import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { gzipSync } from 'node:zlib';
import type { PGlite } from '@electric-sql/pglite';
import { expect, it } from 'vitest';
import { openDatabase } from '../scripts/local/stack.mjs';

const open = () => openDatabase(undefined as unknown as string);
/** The same calls as forma_api/backup.py. */
async function copy(db: PGlite) {
  const tables: Record<string, unknown[]> = {};
  for (const { t } of (await db.query<{ t: string }>('select public.backup_tables() t')).rows)
    tables[t] = (await db.query<{ r: unknown[] }>('select public.backup_rows($1,0,1000) r', [t])).rows[0].r;
  return tables;
}

it('a backup fills a new database with the same content, and never one that is in use', { timeout: 60000 }, async () => {
  const [from, to] = [await open(), await open()];
  const [user, email] = [randomUUID(), "o'brien@x.test"];
  await from.query("insert into auth.users(id,email,password) values($1,$2,'secret')", [user, email]);
  await from.query('select public.create_workspace($1,$2,$3,$4,$5)', [user, email, 'Zoë $rows$ \\ "x"', 'Pumps\nLtd', 'trial']);
  const project = (await from.query<{ id: string }>('select id from public.create_project($1,$2)', [user, 'Pump'])).rows[0].id;
  const job = (await from.query<{ v: string }>("select public.start_design_job($1,$2,'chat','{\"base\":0,\"message\":\"hi\"}','test') v", [project, user])).rows[0].v;
  await from.query("select public.reserve_ai($1,'m',0.1,0.00001,1000)", [job]);
  await from.query("update public.design_jobs set status='done' where id=$1", [job]);
  await from.query("select public.note_error('x','y')");
  const tables = await copy(from);
  expect(Object.keys(tables)).not.toContain('app_errors');
  await expect(from.query("select public.backup_rows('app_errors',0,10)")).rejects.toThrow('NOT_FOUND');

  const folder = mkdtempSync(path.join(tmpdir(), 'backup-')),
    file = path.join(folder, 'b.json.gz'),
    out = path.join(folder, 'b.sql');
  writeFileSync(file, gzipSync(JSON.stringify({ people: [{ id: user, email, email_confirmed_at: '2026-12-01T00:00:00Z', created_at: '2026-12-01T00:00:00Z' }], tables })));
  execFileSync(process.platform === 'win32' ? 'python' : 'python3', ['scripts/restore_backup.py', file, out]);
  const sql = readFileSync(out, 'utf8');
  await to.exec(sql);
  expect(await copy(to)).toEqual(tables);
  expect((await to.query('select id,email from auth.users')).rows).toEqual([{ id: user, email }]);
  // New rows get new numbers.
  const next = (await to.query<{ v: string }>("select public.start_design_job($1,$2,'chat','{\"base\":0,\"message\":\"hi\"}','test') v", [project, user])).rows[0].v;
  await to.query("select public.reserve_ai($1,'m',0.1,0.00001,1000)", [next]);
  await expect(to.exec(sql)).rejects.toThrow('already has projects');
  await Promise.all([from.close(), to.close()]);
});
