// A small stand-in for Supabase, for trying Forma on one computer.
// Real PostgreSQL (PGlite) runs the project's own migrations; this file adds only
// the parts of the REST, sign-in and storage services that Forma calls.
// It listens on this computer only. For a company server use deploy/onprem instead.
import { PGlite } from '@electric-sql/pglite';
import { createServer } from 'node:http';
import { createHmac, randomBytes, randomInt, randomUUID, scryptSync, timingSafeEqual } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const OPERATORS = { eq: '=', neq: '<>', gt: '>', gte: '>=', lt: '<', lte: '<=', like: 'like' };
const word = (name) => {
  if (!/^[a-z_][a-z0-9_]*$/i.test(name)) throw fail(400, 'Invalid name');
  return `"${name}"`;
};
const fail = (status, message) => Object.assign(new Error(message), { status });

export async function openDatabase(folder, migrations = 'supabase/migrations') {
  // Decimal numbers arrive as numbers, as from the real REST service, and not as text.
  const db = new PGlite(folder, { parsers: { 1700: Number } });
  const fresh = !(await db.query("select 1 from pg_namespace where nspname='auth'")).rows.length;
  if (fresh)
    await db.exec(`create role anon; create role authenticated; create role service_role bypassrls;
      create schema auth; create schema storage;
      create table auth.users(id uuid primary key, email text unique, password text);
      create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
      grant usage on schema public,auth,storage to anon,authenticated,service_role;
      grant execute on function auth.uid() to authenticated;
      create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);
      create table public.local_migrations(name text primary key); alter table public.local_migrations enable row level security;`);
  await db.exec(`alter table auth.users add column if not exists email_confirmed_at timestamptz default now(),
    add column if not exists code text, add column if not exists code_kind text, add column if not exists code_until timestamptz;`);
  for (const file of readdirSync(migrations)
    .filter((f) => f.endsWith('.sql'))
    .sort()) {
    if ((await db.query('select 1 from public.local_migrations where name=$1', [file])).rows.length)
      continue;
    await db.exec(readFileSync(path.join(migrations, file), 'utf8'));
    await db.query('insert into public.local_migrations values($1)', [file]);
  }
  return db;
}

function where(params, values) {
  const parts = [];
  for (const [key, raw] of params) {
    if (['select', 'order', 'limit', 'offset', 'on_conflict'].includes(key)) continue;
    const [column, inner] = key.split('.');
    if (inner) throw fail(400, 'Joined filters are not available in the local stack');
    const [, not, operator, value] = raw.match(/^(not\.)?([a-z]+)\.([\s\S]*)$/) ?? [];
    let test;
    if (operator === 'is')
      test = `${word(column)} is ${{ null: 'null', true: 'true', false: 'false' }[value] ?? 'null'}`;
    else if (operator === 'in') {
      const list = value
        .replace(/^\(|\)$/g, '')
        .split(',')
        .filter(Boolean);
      test = list.length
        ? `${word(column)}::text in (${list.map((v) => `$${values.push(v)}`).join(',')})`
        : 'false';
    } else if (OPERATORS[operator])
      test =
        operator === 'like'
          ? `${word(column)} like $${values.push(value.replaceAll('*', '%'))}`
          : `${word(column)} ${OPERATORS[operator]} $${values.push(value)}`;
    else throw fail(400, `Unsupported filter ${raw}`);
    parts.push(not ? `not (${test})` : test);
  }
  return parts.length ? ` where ${parts.join(' and ')}` : '';
}

async function rest(db, method, name, params, body, prefer) {
  if (name.startsWith('rpc/')) {
    const fn = name.slice(4);
    const info = (
      await db.query(
        `select p.proretset, t.typname, p.proargnames names, array(select format_type(x,null) from unnest(p.proargtypes) x) types
         from pg_proc p join pg_type t on t.oid=p.prorettype where p.pronamespace='public'::regnamespace and p.proname=$1`,
        [fn],
      )
    ).rows.find((r) => Object.keys(body).every((k) => (r.names ?? []).includes(k)));
    if (!info) throw fail(404, 'Function not found');
    const values = [];
    const args = Object.entries(body).map(([key, value]) => {
      const type = info.types[info.names.indexOf(key)];
      values.push(value !== null && /^jsonb?$/.test(type) ? JSON.stringify(value) : value);
      return `${word(key)} => $${values.length}::${type}`;
    });
    const rows = (
      await db.query(`select * from public.${word(fn)}(${args.join(',')}) as result`, values)
    ).rows;
    if (info.typname === 'void') return null;
    return info.proretset
      ? rows.map((r) => ('result' in r && Object.keys(r).length === 1 ? r.result : r))
      : 'result' in (rows[0] ?? {})
        ? rows[0].result
        : (rows[0] ?? null);
  }
  const table = `public.${word(name)}`,
    values = [];
  const kinds = Object.fromEntries(
    (
      await db.query(
        "select column_name, data_type from information_schema.columns where table_schema='public' and table_name=$1",
        [name],
      )
    ).rows.map((r) => [r.column_name, r.data_type]),
  );
  const put = (key, value) =>
    `$${values.push(value !== null && /^jsonb?$/.test(kinds[key]) ? JSON.stringify(value) : value)}`;
  if (method === 'GET') {
    const select = params.get('select');
    const columns =
      !select || select === '*'
        ? '*'
        : select
            .split(',')
            .map((c) => word(c.trim()))
            .join(',');
    const order = (params.get('order') ?? '')
      .split(',')
      .filter(Boolean)
      .map((o) => {
        const [column, way] = o.split('.');
        return `${word(column)} ${way === 'desc' ? 'desc' : 'asc'}`;
      });
    const limit = Number(params.get('limit') ?? 1000);
    return (
      await db.query(
        `select ${columns} from ${table}${where(params, values)}${order.length ? ` order by ${order}` : ''} limit ${Math.trunc(limit)}`,
        values,
      )
    ).rows;
  }
  if (method === 'POST') {
    const saved = [];
    for (const row of Array.isArray(body) ? body : [body]) {
      values.length = 0;
      const keys = Object.keys(row);
      const conflict = params.get('on_conflict');
      const merge =
        conflict && prefer.includes('merge-duplicates')
          ? ` on conflict(${conflict.split(',').map(word)}) do update set ${keys.map((k) => `${word(k)}=excluded.${word(k)}`)}`
          : conflict && prefer.includes('ignore-duplicates')
            ? ' on conflict do nothing'
            : '';
      saved.push(
        ...(
          await db.query(
            `insert into ${table}(${keys.map(word)}) values(${keys.map((k) => put(k, row[k]))})${merge} returning *`,
            values,
          )
        ).rows,
      );
    }
    return saved;
  }
  if (method === 'PATCH') {
    const set = Object.entries(body).map(([k, v]) => `${word(k)}=${put(k, v)}`);
    return (
      await db.query(`update ${table} set ${set}${where(params, values)} returning *`, values)
    ).rows;
  }
  if (method === 'DELETE')
    return (await db.query(`delete from ${table}${where(params, values)} returning *`, values))
      .rows;
  throw fail(405, 'Method not available');
}

const hash = (password, salt = randomBytes(16).toString('hex')) =>
  `${salt}:${scryptSync(password, salt, 32).toString('hex')}`;
const matches = (password, stored) => {
  const [salt, value] = stored.split(':');
  return timingSafeEqual(Buffer.from(value, 'hex'), scryptSync(password, salt, 32));
};

export async function startStack({
  folder = '.forma-local',
  port = 54329,
  serviceKey,
  publicKey = 'local-public-key',
}) {
  mkdirSync(path.join(folder, 'files'), { recursive: true });
  const secretFile = path.join(folder, 'secret');
  if (!existsSync(secretFile))
    writeFileSync(secretFile, randomBytes(32).toString('hex'), { mode: 0o600 });
  const secret = readFileSync(secretFile, 'utf8');
  const db = await openDatabase(path.join(folder, 'db'));
  const seal = (value) => {
    const text = Buffer.from(JSON.stringify(value)).toString('base64url');
    return `${text}.${createHmac('sha256', secret).update(text).digest('base64url')}`;
  };
  const open = (token = '') => {
    const [text, mark = ''] = token.split('.');
    const right = createHmac('sha256', secret).update(text).digest('base64url');
    if (mark.length !== right.length || !timingSafeEqual(Buffer.from(mark), Buffer.from(right)))
      throw fail(401, 'Invalid token');
    const value = JSON.parse(Buffer.from(text, 'base64url'));
    if (value.until < Date.now()) throw fail(401, 'Expired token');
    return value;
  };
  const session = (user) => ({
    access_token: seal({ kind: 'access', user: user.id, until: Date.now() + 3600e3 }),
    refresh_token: seal({ kind: 'refresh', user: user.id, until: Date.now() + 30 * 86400e3 }),
    expires_in: 3600,
    user: { id: user.id, email: user.email, email_confirmed_at: user.email_confirmed_at },
  });
  // No email is sent. The code is printed and kept in mail.json, so that you can try sign-up here.
  const sendCode = async (email, kind) => {
    const code = String(randomInt(1e6)).padStart(6, '0');
    await db.query(
      "update auth.users set code=$1, code_kind=$2, code_until=now()+interval '1 hour' where email=$3",
      [code, kind, email],
    );
    writeFileSync(path.join(folder, 'mail.json'), JSON.stringify({ email, kind, code }), {
      mode: 0o600,
    });
    console.log(`[email] To ${email}: your code is ${code}`);
  };
  const userOf = async (token, kind) => {
    const claim = open(token);
    if (claim.kind !== kind) throw fail(401, 'Invalid token');
    const user = (await db.query('select * from auth.users where id=$1', [claim.user])).rows[0];
    if (!user) throw fail(401, 'Unknown user');
    return user;
  };
  const addUser = async (email, password) => {
    const id = randomUUID();
    await db.query('insert into auth.users(id,email,password) values($1,$2,$3)', [
      id,
      email.toLowerCase(),
      hash(password),
    ]);
    return { id, email };
  };
  const disk = (name) => {
    const target = path.resolve(folder, 'files', name);
    if (!target.startsWith(path.resolve(folder, 'files') + path.sep))
      throw fail(400, 'Invalid path');
    return target;
  };

  async function handle(request, url, content) {
    const [, service, , ...rest_] = url.pathname.split('/').map(decodeURIComponent);
    const route = rest_.join('/'),
      admin = request.headers.apikey === serviceKey;
    const json = () => (content.length ? JSON.parse(content) : {});
    if (service === 'rest') {
      if (!admin) throw fail(401, 'Service key required');
      return rest(
        db,
        request.method,
        route,
        url.searchParams,
        content.length ? json() : null,
        request.headers.prefer ?? '',
      );
    }
    if (service === 'auth') {
      if (!admin && request.headers.apikey !== publicKey) throw fail(401, 'API key required');
      const bearer = (request.headers.authorization ?? '').replace('Bearer ', '');
      if (route === 'token') {
        const data = json();
        if (url.searchParams.get('grant_type') === 'refresh_token')
          return session(await userOf(data.refresh_token, 'refresh'));
        const user = (
          await db.query('select * from auth.users where email=$1', [
            String(data.email).toLowerCase(),
          ])
        ).rows[0];
        if (!user || !matches(String(data.password), user.password))
          throw fail(400, 'Invalid login');
        if (!user.email_confirmed_at) throw fail(400, 'Email not confirmed');
        return session(user);
      }
      if (route === 'user') {
        const user = await userOf(bearer, 'access');
        if (request.method === 'PUT')
          await db.query('update auth.users set password=$1 where id=$2', [
            hash(json().password),
            user.id,
          ]);
        return { id: user.id, email: user.email, email_confirmed_at: user.email_confirmed_at };
      }
      if (['signup', 'resend', 'recover', 'verify'].includes(route) && request.method === 'POST') {
        const data = json(),
          email = String(data.email).toLowerCase();
        const find = async () =>
          (await db.query('select * from auth.users where email=$1', [email])).rows[0];
        let user = await find();
        if (route === 'signup') {
          if (user?.email_confirmed_at) return { id: randomUUID(), email }; // the real service does not tell either
          if (!user) user = await addUser(email, String(data.password));
          await db.query('update auth.users set email_confirmed_at=null, password=$1 where id=$2', [
            hash(String(data.password)),
            user.id,
          ]);
          await sendCode(email, 'email');
          return { id: user.id, email };
        }
        if (route === 'resend') {
          if (user && !user.email_confirmed_at) await sendCode(email, 'email');
          return {};
        }
        if (route === 'recover') {
          if (user) await sendCode(email, 'recovery');
          return {};
        }
        if (
          !user?.code ||
          user.code !== String(data.token) ||
          user.code_kind !== data.type ||
          user.code_until < new Date()
        )
          throw fail(403, 'Token has expired or is invalid');
        await db.query(
          'update auth.users set code=null, email_confirmed_at=coalesce(email_confirmed_at,now()) where id=$1',
          [user.id],
        );
        return session(await find());
      }
      if (route === 'logout') return {};
      if (route.startsWith('admin/users') && admin) {
        const id = route.split('/')[2];
        if (request.method === 'GET')
          return {
            users: (
              await db.query('select id,email,email_confirmed_at,now() created_at from auth.users order by id')
            ).rows,
          };
        if (request.method === 'POST') return addUser(json().email, json().password);
        if (request.method === 'PUT')
          await db.query('update auth.users set password=$1 where id=$2', [
            hash(json().password),
            id,
          ]);
        if (request.method === 'DELETE') await db.query('delete from auth.users where id=$1', [id]);
        return {};
      }
    }
    if (service === 'storage') {
      if (admin && route === 'object/sign/cad-private' && request.method === 'POST')
        return json().paths.map((file) => ({
          path: file,
          signedURL: `/object/sign/cad-private/${encodeURI(file)}?token=${seal({
            file,
            write: false,
            until: Date.now() + (json().expiresIn ?? 600) * 1e3,
          })}`,
        }));
      const signed = route.match(/^object\/(upload\/)?sign\/cad-private\/(.+)$/);
      if (signed && request.method === 'POST') {
        if (!admin) throw fail(401, 'Service key required');
        const token = seal({
          file: signed[2],
          write: Boolean(signed[1]),
          until: Date.now() + (signed[1] ? 7200 : (json().expiresIn ?? 600)) * 1e3,
        });
        const link = `/object/${signed[1] ?? ''}sign/cad-private/${encodeURI(signed[2])}?token=${token}`;
        return signed[1] ? { url: link } : { signedURL: link };
      }
      if (signed) {
        const claim = open(url.searchParams.get('token'));
        if (claim.file !== signed[2] || claim.write !== (request.method === 'PUT'))
          throw fail(403, 'Wrong token');
        if (request.method === 'GET')
          return { file: disk(signed[2]), download: url.searchParams.get('download') };
        mkdirSync(path.dirname(disk(signed[2])), { recursive: true });
        writeFileSync(disk(signed[2]), content);
        return { Key: signed[2] };
      }
      if (admin && route === 'object/list/cad-private' && request.method === 'POST') {
        const { prefix, limit = 100, offset = 0 } = json(), folder = disk(prefix);
        if (!existsSync(folder)) return [];
        return readdirSync(folder, { withFileTypes: true })
          .sort((a, b) => (a.name < b.name ? -1 : 1))
          .slice(offset, offset + limit)
          .map((item) => ({ name: item.name, id: item.isDirectory() ? null : item.name }));
      }
      if (admin && route === 'object/cad-private' && request.method === 'DELETE')
        return json().prefixes.map((name) => {
          rmSync(disk(name), { force: true });
          return { name };
        });
      const plain = route.match(/^object\/cad-private\/(.+)$/);
      if (plain && admin) {
        if (request.method === 'GET') return { file: disk(plain[1]) };
        mkdirSync(path.dirname(disk(plain[1])), { recursive: true });
        writeFileSync(disk(plain[1]), content);
        return { Key: plain[1] };
      }
    }
    throw fail(404, 'Not found');
  }

  const server = createServer(async (request, response) => {
    const headers = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': '*',
      'Access-Control-Allow-Methods': 'GET,PUT,OPTIONS',
    };
    if (request.method === 'OPTIONS') return response.writeHead(204, headers).end();
    try {
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      const result = await handle(
        request,
        new URL(request.url, 'http://local'),
        Buffer.concat(chunks),
      );
      if (result?.file) {
        if (!existsSync(result.file)) throw fail(404, 'File not found');
        if (result.download)
          headers['Content-Disposition'] =
            `attachment; filename="${result.download.replace(/[^\w.-]/g, '_')}"`;
        return response
          .writeHead(200, { ...headers, 'Content-Type': 'application/octet-stream' })
          .end(readFileSync(result.file));
      }
      response
        .writeHead(200, { ...headers, 'Content-Type': 'application/json' })
        .end(JSON.stringify(result ?? null));
    } catch (error) {
      response
        .writeHead(error.status ?? 400, { ...headers, 'Content-Type': 'application/json' })
        .end(JSON.stringify({ message: error.message }));
    }
  });
  await new Promise((resolve, reject) =>
    server.once('error', reject).listen(port, '127.0.0.1', resolve),
  );
  return {
    db,
    addUser,
    server,
    url: `http://127.0.0.1:${server.address().port}`,
    close: async () => {
      server.closeAllConnections();
      server.close();
      await db.close();
    },
  };
}
