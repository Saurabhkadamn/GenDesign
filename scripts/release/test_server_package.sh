#!/bin/bash
# Tests the server package as a customer gets it: real containers, a real Supabase, and the whole-app check.
# It needs Linux with Docker, Node or NODE_IMAGE (after npm ci) and the images tagged "test". GitHub runs it for every release:
#   SHAPEVIO_IMAGES=... SHAPEVIO_VERSION=test bash scripts/release/test_server_package.sh
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
supabase="$root/node_modules/@supabase/cli-linux-x64/bin/supabase" # the program itself, so that it needs no Node
if [ -n "${NODE_IMAGE:-}" ]; then # a server without Node uses it in a container
  node() {
    docker run --rm --network host -v "$root:$root:ro" -v "$work:$work:ro" -w "$root" -e FORMA_ACCOUNT -e FORMA_MODEL_HOST \
      -e FORMA_API_ORIGIN -e FORMA_ORIGIN "$NODE_IMAGE" node "$@"
  }
fi
part() { echo; echo "=== $*"; }
never() { if grep "$@"; then echo "This must not happen: $1"; exit 1; fi; } # "! grep" would not stop the script

part "Supabase"
mkdir "$work/shapevio-db" && cd "$work/shapevio-db"
"$supabase" init --yes >/dev/null
"$supabase" start -x studio,realtime,edge-runtime,logflare,vector,imgproxy,postgres-meta,mailpit >/dev/null
"$supabase" status -o env > "$work/supabase.env" 2>/dev/null
value() { sed -n "s/^$1=\"\{0,1\}\([^\"]*\)\"\{0,1\}$/\1/p" "$work/supabase.env" | head -n 1; }

cd "$root/deploy/onprem"
[ ! -e .env ] || { echo "deploy/onprem/.env exists. This test never touches a real installation."; exit 1; }
umask 077
cat > .env <<ENV
SUPABASE_URL=http://supabase_kong_shapevio-db:8000
SUPABASE_PUBLIC_URL=http://127.0.0.1:54321
SUPABASE_PUBLISHABLE_KEY=$(value PUBLISHABLE_KEY)
SUPABASE_SECRET_KEY=$(value SECRET_KEY)
SUPABASE_DATABASE_URL=postgresql://postgres:postgres@supabase_db_shapevio-db:5432/postgres
FORMA_DATABASE_TLS=disable
SUPABASE_NETWORK=supabase_network_shapevio-db
COMPOSE_PROFILES=https
SITE_ADDRESS=localhost
FORMA_ENVIRONMENT=package-test
FORMA_ALLOWED_ORIGINS=http://127.0.0.1:3000,https://localhost
FORMA_SECURE_COOKIES=true
MODEL_ENCRYPTION_KEY=$(openssl rand -base64 32)
FORMA_PRIVATE_MODEL_HOSTS=host.docker.internal
FORMA_PUBLIC_SITE=true
FORMA_LEGAL_NAME=Package Test Ltd
CAD_MEMORY=6g
ENV
cat > "$work/test.yaml" <<'YAML'
services:
  api: { extra_hosts: ["host.docker.internal:host-gateway"] }
YAML
export COMPOSE_FILE="$PWD/compose.yaml:$work/test.yaml"
finish() {
  code=$?
  [ $code = 0 ] || docker compose logs --tail 80 || true
  docker compose down -v >/dev/null 2>&1 || true
  rm -f "$root/deploy/onprem/.env"
  (cd "$work/shapevio-db" && "$supabase" stop --no-backup >/dev/null 2>&1) || true
  exit $code
}
trap finish EXIT

part "Start"
docker compose up -d
password=$(openssl rand -hex 12)
printf 'engineer@forma.test\nEngineer\n%s\n%s\n' "$password" "$password" | docker compose exec -T api python create_admin.py
printf '{"email":"engineer@forma.test","password":"%s"}' "$password" > "$work/account.json"

part "The website, its settings and HTTPS"
page() { curl -fsSk --retry 10 --retry-all-errors --retry-delay 2 "$1"; }
page https://localhost/api/health | grep -q '"configured":true'
page https://localhost/terms | grep -q 'Package Test Ltd'
page http://127.0.0.1:3000/privacy >/dev/null
echo ok

part "The geometry engine has no network, and the API has no more rights than it needs"
docker compose exec -T cad-worker python3 - <<'PY'
import socket
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
except OSError:
    print("ok: no network")
else:
    raise SystemExit("The geometry engine can reach the network")
PY
[ "$(docker compose exec -T api id -u)" = 10001 ]

part "The whole app"
export FORMA_ACCOUNT="$work/account.json" FORMA_MODEL_HOST=host.docker.internal
export FORMA_API_ORIGIN=http://127.0.0.1:3000 FORMA_ORIGIN=http://127.0.0.1:3000
node "$root/scripts/local/smoke.mjs"

part "After a restart, with the database steps run again"
docker compose run --rm database-setup | tee "$work/again.txt"
never applied "$work/again.txt"
docker compose down
docker compose up -d
node "$root/scripts/local/smoke.mjs" --part=versions

part "A server that was switched off and on: Docker starts all parts at the same time"
docker compose kill >/dev/null
docker start $(docker compose ps -aq api cad-worker web https) >/dev/null
for _ in $(seq 60); do curl -fsSk https://localhost/api/health >/dev/null 2>&1 && break; sleep 2; done
node "$root/scripts/local/smoke.mjs" --part=versions

part "A database made by the Supabase tools is taken over"
sql() { docker exec -i supabase_db_shapevio-db psql -q -v ON_ERROR_STOP=1 -U postgres postgres; }
sql <<'SQL'
create schema if not exists supabase_migrations;
create table if not exists supabase_migrations.schema_migrations(version text primary key);
insert into supabase_migrations.schema_migrations select split_part(name,'_',1) from public.forma_migrations on conflict do nothing;
drop table public.forma_migrations;
SQL
docker compose run --rm database-setup | tee "$work/taken.txt"
never applied "$work/taken.txt"

part "Automatic switch-off"
echo "99999.0 1.0" > "$work/uptime"
off() { UPTIME_FILE="$work/uptime" SWITCH_OFF_COMMAND="echo SWITCHED-OFF" sh "$root/deploy/aws/switch-off.sh"; }
if who | grep -q .; then echo "skipped: somebody is signed in on this computer"; else
  off > "$work/off.txt"; never SWITCHED-OFF "$work/off.txt" # it was used a moment ago
  docker compose exec -T api touch -d '40 minutes ago' /work/last-activity
  off | grep SWITCHED-OFF
fi

part "All checks of the server package passed"
