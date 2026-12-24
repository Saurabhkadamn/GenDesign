// Start Forma on this computer: database, API, CAD worker and web app.
//   node scripts/local/start.mjs            (Ctrl+C stops everything)
// First run writes a sign-in for you to .forma-local/account.json.
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import path from 'node:path';
import { startPolar } from './polar.mjs';
import { startStack } from './stack.mjs';

const root = path.resolve(import.meta.dirname, '../..');
process.chdir(root);
const folder = path.join(root, '.forma-local'),
  windows = process.platform === 'win32';
const python = (project) =>
  path.join(root, project, '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
const cad = process.env.FORMA_CAD_PYTHON ?? python('runtimes/python'),
  api = process.env.FORMA_API_PYTHON ?? python('apps/api');
for (const [name, file, project] of [
  ['FORMA_CAD_PYTHON', cad, 'runtimes/python'],
  ['FORMA_API_PYTHON', api, 'apps/api'],
])
  if (!existsSync(file)) {
    console.error(
      `Python for ${project} was not found. Run "uv sync --project ${project}", or set ${name}.`,
    );
    process.exit(1);
  }
const ports = {
  stack: 54329,
  polar: 54331,
  api: Number(process.env.FORMA_API_PORT ?? 8000),
  web: Number(process.env.PORT ?? 3000),
};

// Two copies must never open the same database, so look before touching it.
for (const port of Object.values(ports))
  await new Promise((resolve) => {
    const probe = createServer();
    probe.once('error', () => {
      console.error(
        `Port ${port} is already used. Another copy may be running. Stop it first, then start again.`,
      );
      process.exit(1);
    });
    probe.listen(port, '127.0.0.1', () => probe.close(resolve));
  });

const keyFile = path.join(folder, 'keys.json'),
  accountFile = path.join(folder, 'account.json');
const serviceKey = randomBytes(24).toString('hex');
const stack = await startStack({ folder, port: ports.stack, serviceKey });
const polar = await startPolar({ port: ports.polar, api: `http://127.0.0.1:${ports.api}` });
if (!existsSync(keyFile))
  writeFileSync(keyFile, JSON.stringify({ encryption: randomBytes(32).toString('base64') }), {
    mode: 0o600,
  });
if (!existsSync(accountFile)) {
  const account = {
    email: 'engineer@forma.test',
    password: randomBytes(9).toString('base64url') + 'aA1',
  };
  const user = await stack.addUser(account.email, account.password);
  await stack.db.query(
    "insert into public.profiles(id,email,display_name,role,must_change_password) values($1,$2,'Engineer','admin',false)",
    [user.id, account.email],
  );
  writeFileSync(accountFile, JSON.stringify(account, null, 2), { mode: 0o600 });
}
const env = {
  ...process.env,
  SUPABASE_URL: stack.url,
  SUPABASE_SECRET_KEY: serviceKey,
  SUPABASE_PUBLISHABLE_KEY: 'local-public-key',
  SUPABASE_DATABASE_URL: '',
  MODEL_ENCRYPTION_KEY: JSON.parse(readFileSync(keyFile)).encryption,
  FORMA_ENVIRONMENT: 'local',
  FORMA_EXECUTOR: 'local',
  FORMA_WORK_DIR: path.join(folder, 'work'),
  FORMA_ALLOWED_ORIGINS: `http://127.0.0.1:${ports.web},http://localhost:${ports.web}`,
  FORMA_API_ORIGIN: `http://127.0.0.1:${ports.api}`,
  LANGSMITH_TRACING: 'false',
  FORMA_PUBLIC_SITE: process.env.FORMA_PUBLIC_SITE ?? 'true',
  CRON_SECRET: 'local-daily-tasks',
  RESEND_API_KEY: '',
  ...polar.env,
  NEXT_TELEMETRY_DISABLED: '1',
};
const children = [
  ['cad', cad, ['-u', 'runtimes/python/cad_worker.py', '--no-isolation', '--single'], root],
  [
    'api',
    api,
    ['-m', 'uvicorn', 'forma_api.main:app', '--host', '127.0.0.1', '--port', String(ports.api)],
    path.join(root, 'apps/api'),
  ],
  [
    'web',
    process.execPath,
    [
      path.join(root, 'node_modules/next/dist/bin/next'),
      'dev',
      '--hostname',
      '127.0.0.1',
      '--port',
      String(ports.web),
    ],
    path.join(root, 'apps/web'),
  ],
].map(([name, command, args, cwd]) => {
  const child = spawn(command, args, { cwd, env, stdio: ['ignore', 'pipe', 'pipe'] });
  for (const stream of [child.stdout, child.stderr])
    stream.on('data', (text) =>
      process.stdout.write(String(text).replace(/^(?=.)/gm, `[${name}] `)),
    );
  child.on('exit', (code) => {
    if (!stopping) {
      console.error(`[${name}] stopped (code ${code}).`);
      stop(1);
    }
  });
  return child;
});
let stopping = false;
async function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  for (const child of children) child.kill();
  polar.close();
  await stack.close();
  process.exit(code);
}
process.on('SIGINT', () => stop());
process.on('SIGTERM', () => stop());
console.log(`\nShapevio: http://127.0.0.1:${ports.web}\nYour sign-in is in ${accountFile}\n`);
